/**
 * 真实双端口 HTTP 测试靶场：
 * - mainServer（端口 A）：主页面，含 2 层嵌套 Open Shadow DOM、动态延迟元素、卸载再重建元素、
 *   歧义元素组、网络请求 API、Cookie/Storage 隔离页、登录态页；
 * - iframeServer（端口 B，不同端口即真实跨域）：提供 OOPIF 跨源 iframe 文档。
 */
import * as http from 'http';
import type { AddressInfo } from 'net';

export interface ArenaHandle {
  mainUrl: string;
  iframeOrigin: string;
  close: () => Promise<void>;
}

function listenOnRandomPort(server: http.Server): Promise<number> {
  return new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const addr = server.address() as AddressInfo;
      resolve(addr.port);
    });
  });
}

function closeServer(server: http.Server): Promise<void> {
  return new Promise((resolve) => server.close(() => resolve()));
}

export async function startArenaServer(): Promise<ArenaHandle> {
  const iframeServer = http.createServer((req, res) => {
    if (req.url === '/frame') {
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
      res.end(`<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>Cross-Origin Frame</title></head>
<body>
  <h2 data-testid="frame-heading">跨源子页面</h2>
  <label for="frame-input">子页面口令</label>
  <input id="frame-input" data-testid="frame-input" placeholder="输入子页面口令" />
  <button id="frame-submit" data-testid="frame-submit" type="button">提交子表单</button>
  <p id="frame-result" data-testid="frame-result">等待提交</p>
  <script>
    document.getElementById('frame-submit').addEventListener('click', () => {
      const val = document.getElementById('frame-input').value;
      document.getElementById('frame-result').textContent = '跨源已收到:' + val;
    });
  </script>
</body>
</html>`);
      return;
    }
    res.writeHead(404);
    res.end('not found');
  });

  const iframePort = await listenOnRandomPort(iframeServer);
  const iframeOrigin = `http://127.0.0.1:${iframePort}`;

  const mainServer = http.createServer((req, res) => {
    const url = new URL(req.url || '/', 'http://127.0.0.1');

    if (url.pathname === '/api/data') {
      res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
      res.end(JSON.stringify({ source: 'live-backend', value: 'REAL_DATA_2026' }));
      return;
    }

    if (url.pathname === '/api/login' && req.method === 'POST') {
      let raw = '';
      req.on('data', (c) => (raw += c));
      req.on('end', () => {
        let user = 'tester';
        try {
          user = JSON.parse(raw).username || 'tester';
        } catch {
          /* ignore */
        }
        res.writeHead(200, {
          'Content-Type': 'application/json; charset=utf-8',
          'Set-Cookie': `arena_session=${encodeURIComponent(user)}; Path=/; SameSite=Lax`,
        });
        res.end(JSON.stringify({ ok: true, user }));
      });
      return;
    }

    if (url.pathname === '/storage') {
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
      res.end(`<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>Storage Isolation</title></head>
<body>
  <h1>隔离测试页</h1>
  <pre id="state" data-testid="storage-state"></pre>
  <script>
    function render() {
      document.getElementById('state').textContent = JSON.stringify({
        cookie: document.cookie,
        local: localStorage.getItem('iso_key'),
        session: sessionStorage.getItem('iso_key'),
      });
    }
    window.__writeState = (val) => {
      document.cookie = 'iso_key=' + val + '; path=/';
      localStorage.setItem('iso_key', val);
      sessionStorage.setItem('iso_key', val);
      render();
    };
    render();
  </script>
</body>
</html>`);
      return;
    }

    if (url.pathname === '/login') {
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
      res.end(`<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>Arena Login</title></head>
<body>
  <h1>登录页</h1>
  <label for="u">用户名</label>
  <input id="u" data-testid="login-user" placeholder="输入用户名" />
  <button id="login-btn" data-testid="login-btn" type="button">登录</button>
  <script>
    document.getElementById('login-btn').addEventListener('click', async () => {
      const username = document.getElementById('u').value || 'alice';
      await fetch('/api/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username }),
      });
      localStorage.setItem('arena_user', username);
      location.href = '/dashboard';
    });
  </script>
</body>
</html>`);
      return;
    }

    if (url.pathname === '/dashboard') {
      const cookie = req.headers.cookie || '';
      const match = cookie.match(/arena_session=([^;]+)/);
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
      if (!match) {
        res.end(`<!doctype html><html><body><h1 data-testid="auth-status">UNAUTHORIZED</h1></body></html>`);
        return;
      }
      const user = decodeURIComponent(match[1]);
      res.end(`<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>Arena Dashboard</title></head>
<body>
  <h1 data-testid="auth-status">WELCOME:${user}</h1>
  <p data-testid="ls-user"></p>
  <script>
    document.querySelector('[data-testid="ls-user"]').textContent = localStorage.getItem('arena_user') || '';
  </script>
</body>
</html>`);
      return;
    }

    // 主测试靶场页
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
    res.end(`<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>Chromium Verification Arena</title></head>
<body>
  <h1 data-testid="arena-title">Chromium 自动化测试靶场</h1>

  <!-- 1. 多策略定位与唯一性冲突区 -->
  <section id="basic-section">
    <label for="order-code">订单编号</label>
    <input id="order-code" data-testid="order-input" placeholder="请输入订单编号" />
    <button id="unique-submit" data-testid="unique-submit" type="button">确认下单</button>
    <span id="order-status" data-testid="order-status">待提交</span>

    <div class="dup-group">
      <button class="dup-btn" data-testid="dup-1" type="button">重复操作</button>
      <button class="dup-btn" data-testid="dup-2" type="button">重复操作</button>
    </div>
  </section>

  <!-- 2. 嵌套两层 Open Shadow DOM -->
  <section id="shadow-section">
    <outer-shadow-host id="outer-host"></outer-shadow-host>
  </section>

  <!-- 3. 真跨源 iframe（不同端口） -->
  <section id="iframe-section">
    <iframe id="cross-origin-frame" src="${iframeOrigin}/frame" width="480" height="180"></iframe>
  </section>

  <!-- 4. 动态延迟加载 & 销毁重建区 -->
  <section id="dynamic-section">
    <div id="delayed-mount"></div>
    <div id="flaky-remount"></div>
    <p id="dynamic-result" data-testid="dynamic-result">未触发</p>
  </section>

  <!-- 5. 网络请求区（用于打桩 vs 直连验证） -->
  <section id="network-section">
    <button id="fetch-data-btn" data-testid="fetch-data-btn" type="button">拉取接口数据</button>
    <p id="api-result" data-testid="api-result">未加载</p>
  </section>

  <script>
    document.getElementById('unique-submit').addEventListener('click', () => {
      const code = document.getElementById('order-code').value;
      document.getElementById('order-status').textContent = '已提交:' + code;
    });

    // 构建 2 层嵌套 Open Shadow DOM
    class InnerWidget extends HTMLElement {
      connectedCallback() {
        const sr = this.attachShadow({ mode: 'open' });
        sr.innerHTML = \`
          <div class="inner-box">
            <input id="shadow-input" data-testid="deep-shadow-input" placeholder="Shadow内部输入" />
            <button id="shadow-btn" data-testid="deep-shadow-btn" type="button">穿透点击</button>
            <span id="shadow-out" data-testid="deep-shadow-out">初始</span>
          </div>
        \`;
        sr.getElementById('shadow-btn').addEventListener('click', () => {
          const v = sr.getElementById('shadow-input').value;
          sr.getElementById('shadow-out').textContent = 'Shadow收到:' + v;
        });
      }
    }
    class OuterHost extends HTMLElement {
      connectedCallback() {
        const sr = this.attachShadow({ mode: 'open' });
        sr.innerHTML = '<div class="outer-wrap"><inner-shadow-widget></inner-shadow-widget></div>';
      }
    }
    customElements.define('inner-shadow-widget', InnerWidget);
    customElements.define('outer-shadow-host', OuterHost);

    // 动态延迟出现（320ms 后才挂载）
    setTimeout(() => {
      const btn = document.createElement('button');
      btn.id = 'delayed-btn';
      btn.setAttribute('data-testid', 'delayed-btn');
      btn.textContent = '延迟加载按钮';
      btn.addEventListener('click', () => {
        document.getElementById('dynamic-result').textContent = '延迟按钮已点击';
      });
      document.getElementById('delayed-mount').appendChild(btn);
    }, 320);

    // 易失重建元素：先挂载临时节点 -> 140ms 后销毁 -> 340ms 后挂载最终节点
    const remountRoot = document.getElementById('flaky-remount');
    const tempBtn = document.createElement('button');
    tempBtn.setAttribute('data-testid', 'remount-btn');
    tempBtn.textContent = '旧节点';
    tempBtn.disabled = true;
    remountRoot.appendChild(tempBtn);

    setTimeout(() => {
      remountRoot.innerHTML = '';
    }, 140);

    setTimeout(() => {
      const finalBtn = document.createElement('button');
      finalBtn.setAttribute('data-testid', 'remount-btn');
      finalBtn.textContent = '重建完成按钮';
      finalBtn.addEventListener('click', () => {
        document.getElementById('dynamic-result').textContent = '重建节点已点击';
      });
      remountRoot.appendChild(finalBtn);
    }, 340);

    // 接口拉取
    document.getElementById('fetch-data-btn').addEventListener('click', async () => {
      const resp = await fetch('/api/data');
      const data = await resp.json();
      document.getElementById('api-result').textContent = data.source + ':' + data.value;
    });
  </script>
</body>
</html>`);
  });

  const mainPort = await listenOnRandomPort(mainServer);
  return {
    mainUrl: `http://127.0.0.1:${mainPort}`,
    iframeOrigin,
    close: async () => {
      await Promise.all([closeServer(mainServer), closeServer(iframeServer)]);
    },
  };
}
