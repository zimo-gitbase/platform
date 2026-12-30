#!/bin/sh
# 启动 TS 执行服务（Playwright Test runner，栈迁移第一步）。
# 首次使用先装依赖：cd runner && npm install && npx playwright install chromium
# 端口策略：默认 8931（RUNNER_PORT 可改）；被占用时自动顺延，实际端口会打印出来，
# 后端要用打印出的端口启动：EXECUTOR_TS_URL=http://127.0.0.1:<实际端口> sh start-dev.sh
set -e
cd "$(dirname "$0")/runner" || exit 1
npm run build
PORT=$(node -e '
const net = require("net");
let p = parseInt(process.env.RUNNER_PORT || "8931", 10);
const end = p + 20;
(function t() {
  const s = net.createServer();
  s.once("error", () => { p++; if (p < end) { t(); } else { process.exit(1); } });
  s.once("listening", () => s.close(() => console.log(p)));
  s.listen(p, "127.0.0.1");
})();
') || { echo "8931 起的 20 个端口全被占用，无法启动 runner"; exit 1; }
if [ "$PORT" != "${RUNNER_PORT:-8931}" ]; then
  echo "⚠️ 默认端口 ${RUNNER_PORT:-8931} 已被占用，runner 自动改用 $PORT"
fi
echo "runner 启动： http://127.0.0.1:$PORT —— 后端请带 EXECUTOR_TS_URL=http://127.0.0.1:$PORT 启动"
# A private per-checkout key allows the local Django backend, not an arbitrary
# browser request, to launch trusted local project scripts through Runner.
PLATFORM_RUNNER_LOCAL_KEY=$(node -e '
const fs=require("fs"), os=require("os"), path=require("path"), crypto=require("crypto");
const dir=path.join(os.homedir(),".cache","platform-runtime");
fs.mkdirSync(dir,{recursive:true,mode:0o700});
const file=path.join(dir,crypto.createHash("sha256").update(fs.realpathSync("..")).digest("hex").slice(0,24)+".key");
try {fs.writeFileSync(file,crypto.randomBytes(32).toString("hex"),{mode:0o600,flag:"wx"})} catch(e){if(e.code!=="EEXIST")throw e}
const stat=fs.lstatSync(file);if(!stat.isFile()||(stat.mode&0o077)!==0||(process.getuid&&stat.uid!==process.getuid()))throw Error("本机运行凭据权限不正确");
const key=fs.readFileSync(file,"utf8").trim();if(!/^[a-f0-9]{64}$/.test(key))throw Error("本机运行凭据格式不正确");process.stdout.write(key)
')
export PLATFORM_RUNNER_LOCAL_KEY
PORT="$PORT" npm start
