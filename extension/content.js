// 元素提取（用户主动触发才注入）：收集可交互元素，生成多候选定位与稳定性评分。
// 隐私：不采集输入值、密码、Cookie/Token；文本只取可访问名并截断。
(function () {
  function cssPath(el) {
    const parts = [];
    let node = el;
    while (node && node.nodeType === 1 && parts.length < 6) {
      let part = node.tagName.toLowerCase();
      if (node.id) { part += '#' + node.id; parts.unshift(part); break; }
      const parent = node.parentElement;
      if (parent) {
        const idx = Array.from(parent.children).indexOf(node) + 1;
        part += `:nth-child(${idx})`;
      }
      parts.unshift(part);
      node = node.parentElement;
    }
    return parts.join(' > ');
  }
  function locatorsFor(el) {
    const locators = [];
    const testid = el.getAttribute('data-testid');
    if (testid) locators.push({ strategy: 'data-testid', value: `[data-testid="${testid}"]`, score: 100 });
    if (el.id) locators.push({ strategy: 'id', value: `#${el.id}`, score: 90 });
    const aria = el.getAttribute('aria-label');
    if (aria) locators.push({ strategy: 'aria-label', value: `[aria-label="${aria}"]`, score: 80 });
    locators.push({ strategy: 'css', value: cssPath(el), score: 50 });
    return locators;
  }
  const selector = 'a, button, input, select, textarea, [role="button"], [data-testid]';
  const elements = [];
  document.querySelectorAll(selector).forEach((el, i) => {
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;
    const name = (el.getAttribute('data-testid') || el.id || (el.textContent || '').trim().slice(0, 30) || `${el.tagName.toLowerCase()}_${i}`).replace(/\s+/g, '_');
    elements.push({ name, semantic: (el.getAttribute('aria-label') || (el.textContent || '').trim().slice(0, 80)), locators: locatorsFor(el) });
  });
  return { url: location.href, title: document.title, elements: elements.slice(0, 300) };
})();
