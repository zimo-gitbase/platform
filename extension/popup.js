// 记住上次填的项目/地址/Token，同步时带上登录令牌（平台开启登录校验后必需）
const fields = ['pid', 'api', 'token'];
chrome.storage.local.get(fields, (saved) => {
  for (const f of fields) if (saved[f]) document.getElementById(f).value = saved[f];
});
document.getElementById('extract').addEventListener('click', async () => {
  const out = document.getElementById('out');
  const pid = Number(document.getElementById('pid').value);
  const apiBase = document.getElementById('api').value;
  const token = document.getElementById('token').value.trim();
  chrome.storage.local.set({ pid: String(pid), api: apiBase, token });
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  const results = await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ['content.js'] });
  const payload = results[0].result;
  payload.project_id = pid;
  const headers = { 'Content-Type': 'application/json' };
  if (token) headers['Authorization'] = 'Bearer ' + token;
  const res = await fetch(apiBase + '/api/assets/elements/sync', {
    method: 'POST', headers, body: JSON.stringify(payload)
  });
  out.textContent = res.status === 401
    ? '同步失败：未登录或 Token 无效，请在平台「元素库」页复制最新 Token'
    : '同步结果：' + (await res.text());
});
