// 可点击元素发现（供自动抓取的点击驱动探索）：
// 只返回「切换视图/导航」类候选，排除表单提交与危险动作；每个候选带文本、最佳选择器与 DOM 路径。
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
  function domPath(el) {
    const path = [];
    let node = el;
    while (node && node.nodeType === 1 && node !== document.body) {
      const parent = node.parentElement;
      if (!parent) break;
      path.unshift(Array.from(parent.children).indexOf(node));
      node = parent;
    }
    return path;
  }
  function visible(el) {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return false;
    const st = getComputedStyle(el);
    return st.visibility !== 'hidden' && st.display !== 'none';
  }
  // 弹窗打开时，弹窗外的候选都被遮罩盖住、真人点不到，一律跳过（只探索弹窗内部）
  const modalRoots = Array.from(
    document.querySelectorAll('[role="dialog"], dialog, .el-dialog, .ant-modal, [id*="modal" i]')
  ).filter((m) => { const r = m.getBoundingClientRect(); return r.width > 0 && r.height > 0; });
  function coveredByModal(el) {
    if (!modalRoots.length) return false;
    if (modalRoots.some((m) => m.contains(el))) return false;
    const r = el.getBoundingClientRect();
    const cx = r.x + r.width / 2, cy = r.y + r.height / 2;
    if (cx < 0 || cy < 0 || cx >= innerWidth || cy >= innerHeight) return false;
    const top = document.elementFromPoint(cx, cy);
    if (!top || top === el || el.contains(top)) return false;
    if (modalRoots.some((m) => m.contains(top))) return true;
    const hint = ((typeof top.className === 'string' ? top.className : '') + ' ' + (top.id || '')).toLowerCase();
    return /(overlay|mask|backdrop)/.test(hint);
  }
  const selector = [
    'a[href]', 'button', '[role="button"]', '[role="menuitem"]', '[role="tab"]',
    '[data-toggle="tab"]', '.el-menu-item', '.ant-menu-item', '.el-tabs__item',
    '.nav-item', '.menu-item', '[onclick]'
  ].join(', ');
  const out = [];
  const seen = new Set();
  // A persistent sidebar can exhaust the sampling budget before an already-allowed content tab.
  // Prefer explicit, unselected ARIA tabs; this changes traversal order, not permitted actions.
  const priority = (el) => el.getAttribute('role') === 'tab' && el.getAttribute('aria-selected') !== 'true' ? 0 : 1;
  Array.from(document.querySelectorAll(selector)).sort((a, b) => priority(a) - priority(b)).forEach((el) => {
    if (out.length >= 40) return;
    if (!visible(el)) return;
    if (coveredByModal(el)) return;
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') return;
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (type === 'submit' || type === 'file' || type === 'reset') return;
    const href = tag === 'a' ? (el.getAttribute('href') || '') : '';
    if (href.startsWith('javascript:') || href === '#') return;
    // 表单内的按钮多为提交类动作，一律跳过（链接除外，其点击通常是导航）
    if (tag !== 'a' && el.closest('form')) return;
    // 标签取 aria-label 或可见文本的第一行：菜单项常带第二行的计数徽标（如「归档\n1」），不能拼进名字
    const rawText = el.getAttribute('aria-label') || el.innerText || el.textContent || '';
    const text = (rawText.split('\n').map(s => s.trim()).filter(Boolean)[0] || '')
      .replace(/\s+/g, ' ').slice(0, 40);
    let sel = '';
    if (el.id) sel = '#' + CSS.escape(el.id);
    else if (el.getAttribute('data-testid')) sel = `[data-testid="${el.getAttribute('data-testid')}"]`;
    else sel = cssPath(el);
    const key = sel + '|' + text;
    if (seen.has(key)) return;
    seen.add(key);
    out.push({ text, tag, href, role: el.getAttribute("role") || "", selector: sel, path: domPath(el) });
  });
  return out;
})();
