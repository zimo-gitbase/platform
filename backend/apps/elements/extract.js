// 元素提取（用户主动触发才注入）：收集可交互元素，生成多候选定位与稳定性评分。
// 隐私：不采集输入值、密码、Cookie/Token；说明文字只取可访问名/占位符并截断。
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
  function regionOf(el) {
    // 按网站版式给元素打区域：弹窗 / 导航 / 页头 / 页脚 / 主体，展示时按区域上下分组。
    // 很多应用侧边栏是普通 div（无 nav/aside 标签），故除语义标签外还要看
    // 祖先的 class/id 命名与版式几何（贴边的高瘦列 = 导航，贴顶的宽矮条 = 页头）。
    if (el.closest('[role="dialog"], dialog, .el-dialog, .ant-modal, [id*="modal" i]')) return '弹窗';
    const hintOf = (n) => (((typeof n.className === 'string' ? n.className : '') + ' ' + (n.id || '')).toLowerCase());
    let node = el;
    for (let depth = 0; node && depth < 8; depth++, node = node.parentElement) {
      const tag = node.tagName;
      if (tag === 'NAV' || tag === 'ASIDE') return '导航';
      if (tag === 'HEADER') return '页头';
      if (tag === 'FOOTER') return '页脚';
      const hint = hintOf(node);
      if (/(^|[\s_-])(side|sider|sidebar|menu|nav|drawer|rail)([\s_-]|$)/.test(hint)) return '导航';
      if (/(header|topbar|appbar|app-bar|navbar)/.test(hint)) return '页头';
      if (/(footer)/.test(hint)) return '页脚';
      try {
        const r = node.getBoundingClientRect();
        if (depth >= 1 && r.width > 0) {
          if (r.x <= 4 && r.width <= innerWidth * 0.27 && r.height >= innerHeight * 0.55) return '导航';
          if (r.x + r.width >= innerWidth - 4 && r.width <= innerWidth * 0.27 && r.height >= innerHeight * 0.55) return '导航';
          if (r.y <= 4 && r.height <= innerHeight * 0.16 && r.width >= innerWidth * 0.6) return '页头';
          if (r.y + r.height >= innerHeight - 4 && r.height <= innerHeight * 0.16 && r.width >= innerWidth * 0.6) return '页脚';
        }
      } catch (e) { /* 几何判定失败不影响抓取 */ }
    }
    return '主体';
  }
  function labelText(el) {
    // 表单控件的说明：优先 <label for> / 包裹的 label，其次相邻单元格/表单项里的 label
    try {
      if (el.id) {
        const lab = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
        if (lab) return (lab.innerText || '').trim();
      }
      const wrap = el.closest('label');
      if (wrap) return (wrap.innerText || '').trim();
      const item = el.closest('.el-form-item, .ant-form-item, .form-group, .field');
      if (item) {
        const lab = item.querySelector('label');
        if (lab) return (lab.innerText || '').trim();
      }
    } catch (e) { /* 说明拿不到不影响抓取 */ }
    return '';
  }
  function describe(el) {
    // 人能看懂的说明，按可信度择优：aria-label > title > 可见文字 > label > placeholder > 值 > alt > name 属性
    const text = (el.innerText || el.textContent || '').trim().replace(/\s+/g, ' ');
    const cands = [
      el.getAttribute('aria-label'),
      el.getAttribute('title'),
      text,
      labelText(el),
      el.getAttribute('placeholder'),
      el.tagName === 'INPUT' || el.tagName === 'BUTTON' ? el.getAttribute('value') : '',
      el.getAttribute('alt'),
      el.getAttribute('name'),
    ];
    for (const c of cands) {
      const v = (c || '').trim();
      if (v) return v.slice(0, 80);
    }
    return '';
  }
  const modalRoots = Array.from(
    document.querySelectorAll('[role="dialog"], dialog, .el-dialog, .ant-modal, [id*="modal" i]')
  ).filter((m) => { const r = m.getBoundingClientRect(); return r.width > 0 && r.height > 0; });
  function isCovered(el, rect) {
    // 页面上有弹窗打开时，弹窗之外的元素若中心点被弹窗/遮罩盖住，标 covered：
    // 这类元素在截图上看不见，平台里置灰且不打标记，切到「本页」状态才看得到。
    if (!modalRoots.length) return false;
    if (modalRoots.some((m) => m.contains(el))) return false;
    const cx = rect.x + rect.width / 2, cy = rect.y + rect.height / 2;
    if (cx < 0 || cy < 0 || cx >= innerWidth || cy >= innerHeight) return false;
    const top = document.elementFromPoint(cx, cy);
    if (!top || top === el || el.contains(top)) return false;
    if (modalRoots.some((m) => m.contains(top))) return true;
    const hint = ((typeof top.className === 'string' ? top.className : '') + ' ' + (top.id || '')).toLowerCase();
    return /(overlay|mask|backdrop)/.test(hint);
  }
  const selector = 'a, button, input, select, textarea, [role="button"], [data-testid], '
    + '[role="menuitem"], [role="tab"], .el-menu-item, .ant-menu-item, .el-tabs__item, '
    + '.nav-item, .menu-item, [onclick]';
  const elements = [];
  document.querySelectorAll(selector).forEach((el, i) => {
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;
    const desc = describe(el);
    const rawName = el.getAttribute('data-testid') || el.id ||
      el.getAttribute('aria-label') || el.getAttribute('title') ||
      (el.textContent || '').trim().slice(0, 30) || `${el.tagName.toLowerCase()}_${i}`;
    const name = String(rawName).replace(/\s+/g, '_');
    elements.push({
      name, semantic: desc, locators: locatorsFor(el), region: regionOf(el),
      covered: isCovered(el, rect),
      box: { x: Math.round(rect.x), y: Math.round(rect.y),
             w: Math.round(rect.width), h: Math.round(rect.height) },
    });
  });
  return { url: location.href, title: document.title, elements: elements.slice(0, 300) };
})();
