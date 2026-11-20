"""性能域（调研结论落地）：
- k6 协议级压测为主：脚本由目标参数生成，阈值（p95/错误率）做判定，子进程接入（k6 是 AGPL，只调用不打包）；
- Lighthouse 只做前端性能预算（采样级，不逐页全量）：性能分与 LCP/CLS/TBT 对预算判定；
- 硬边界：目标必须命中项目白名单（复用安全扫描的 host_allowed）；VU/时长有硬上限；
  引擎缺失时状态 skipped 并写明安装方式，不假装通过。
阈值未达标自动建性能缺陷（免审批、按标题去重），与功能缺陷同一套 BUG 流转。
"""
from __future__ import annotations
import glob
import json
import os
import subprocess
import tempfile
from pathlib import Path

from apps.projects.security_scan import host_allowed

MAX_VUS = 200
MAX_DURATION_S = 300
MIN_DURATION_S = 5


def _tools_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "tools"


def find_k6() -> str | None:
    from apps.core.engines import find_engine
    return find_engine("K6_BIN", "k6", "k6")


def find_lighthouse() -> str | None:
    from apps.core.engines import find_engine
    found = find_engine("LIGHTHOUSE_BIN", "lighthouse", "lighthouse")
    if found:
        return found
    if "LIGHTHOUSE_BIN" in os.environ:
        # 环境变量已显式设置但指向无效路径：视为未找到，不再回退旧 npm 路径
        return None
    # 兼容旧形态：npm 装在 tools/lighthouse 下的 .bin 入口
    cand = _tools_dir() / "lighthouse" / "node_modules" / ".bin" / "lighthouse"
    if cand.exists():
        return str(cand)
    return None


def find_chrome() -> str | None:
    if os.environ.get("CHROME_PATH"):
        return os.environ["CHROME_PATH"]
    bases = [os.path.expanduser("~/.cache/ms-playwright"),
             os.path.expanduser("~/Library/Caches/ms-playwright")]
    patterns = ("chromium-*/chrome-linux*/chrome",
                "chromium_headless_shell-*/chrome-linux*/headless_shell",
                "chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium",
                "chromium_headless_shell-*/chrome-mac*/headless_shell")
    for base in bases:
        for pattern in patterns:
            hits = sorted(glob.glob(os.path.join(base, pattern)))
            if hits:
                return hits[-1]
    mac_chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    if os.path.exists(mac_chrome):
        return mac_chrome
    from apps.core.engines import find_engine
    return (find_engine("CHROME_PATH", "chromium", "chromium")
            or find_engine("CHROME_PATH", "google-chrome", "chromium"))


def _clamp_config(kind: str, config: dict) -> dict:
    cfg = dict(config or {})
    if kind == "k6":
        cfg["vus"] = max(1, min(MAX_VUS, int(cfg.get("vus", 10))))
        cfg["duration_s"] = max(MIN_DURATION_S, min(MAX_DURATION_S, int(cfg.get("duration_s", 30))))
        cfg["p95_ms"] = float(cfg.get("p95_ms", 500))
        cfg["error_rate_max"] = float(cfg.get("error_rate_max", 0.01))
        cfg["method"] = str(cfg.get("method", "GET")).upper()
    else:
        cfg["min_score"] = float(cfg.get("min_score", 90))
    return cfg


def generate_k6_script(target_url: str, cfg: dict) -> str:
    thresholds = (f"thresholds: {{ http_req_duration: ['p(95)<{cfg['p95_ms']}'], "
                  f"http_req_failed: ['rate<{cfg['error_rate_max']}'] }}")
    if cfg["method"] == "POST":
        call = f"http.post(TARGET, '{{}}', {{ headers: {{ 'Content-Type': 'application/json' }} }})"
    else:
        call = "http.get(TARGET)"
    return f"""import http from 'k6/http';
import {{ check }} from 'k6';

export const options = {{
  vus: {cfg['vus']},
  duration: '{cfg['duration_s']}s',
  {thresholds},
}};

const TARGET = {json.dumps(target_url)};

export default function () {{
  const res = {call};
  check(res, {{ 'status is 2xx/3xx': (r) => r.status >= 200 && r.status < 400 }});
}}
"""


def _create_perf_defect(project, run, user):
    from apps.defects.models import Defect, DefectVersion
    from apps.defects.services import _next_code
    title = f"性能不达标：{run.target_url}（{'；'.join(run.breaches)[:120]}）"
    existing = Defect.objects.filter(project=project, title=title).exclude(
        status__in=["closed", "verified"]).first()
    if existing is not None:
        return existing, False
    defect = Defect.objects.create(project=project, code=_next_code(project), title=title,
                                   severity="major", reporter=user, current_version=1,
                                   source="perf")
    DefectVersion.objects.create(
        defect=defect, version_no=1, status_snapshot="new", created_by=user,
        description=("性能检查未达标。\n目标：" + run.target_url +
                     "\n未达标项：" + "；".join(run.breaches) +
                     "\n指标：" + json.dumps(run.metrics, ensure_ascii=False)),
        reproduce_steps=[f"在性能页对 {run.target_url} 运行 {run.kind} 检查",
                         "查看本次运行指标与阈值", "指标超过阈值即复现"])
    return defect, True


def _run_k6(run, cfg: dict) -> None:
    binary = find_k6()
    if not binary:
        run.status = "skipped"
        run.note = ("未找到 k6 引擎：请把 k6 二进制放到 platform/tools/k6/k6，"
                    "或安装到 PATH，或设置环境变量 K6_BIN 指向它")
        return
    script = generate_k6_script(run.target_url, cfg)
    with tempfile.TemporaryDirectory(prefix="perf_k6_") as td:
        script_path = os.path.join(td, "script.js")
        summary_path = os.path.join(td, "summary.json")
        Path(script_path).write_text(script, encoding="utf-8")
        try:
            proc = subprocess.run([binary, "run", "--summary-export", summary_path, script_path],
                                  capture_output=True, text=True, timeout=cfg["duration_s"] + 90)
        except subprocess.TimeoutExpired:
            run.status = "error"
            run.note = "k6 执行超时被终止"
            return
        output_tail = (proc.stdout or "")[-1500:] + (proc.stderr or "")[-500:]
        if not os.path.exists(summary_path):
            run.status = "error"
            run.note = "k6 未产出汇总（退出码 " + str(proc.returncode) + "）：" + output_tail
            return
        summary = json.loads(Path(summary_path).read_text(encoding="utf-8"))
        m = summary.get("metrics", {})

        def values_of(name):
            raw = m.get(name) or {}
            return raw.get("values", raw)  # k6 0.5x 导出为扁平结构；兼容带 values 包裹的格式

        duration_values = values_of("http_req_duration")
        failed_values = values_of("http_req_failed")
        error_rate = failed_values.get("rate", failed_values.get("value", 0))
        run.metrics = {
            "p95_ms": round(duration_values.get("p(95)", 0), 2),
            "avg_ms": round(duration_values.get("avg", 0), 2),
            "max_ms": round(duration_values.get("max", 0), 2),
            "error_rate": round(error_rate, 4),
            "requests": values_of("http_reqs").get("count", 0),
            "vus": cfg["vus"], "duration_s": cfg["duration_s"],
        }
        if run.metrics["p95_ms"] > cfg["p95_ms"]:
            run.breaches.append(f"p95 {run.metrics['p95_ms']}ms 超过阈值 {cfg['p95_ms']}ms")
        if run.metrics["error_rate"] > cfg["error_rate_max"]:
            run.breaches.append(f"错误率 {run.metrics['error_rate']:.2%} 超过阈值 {cfg['error_rate_max']:.2%}")
        if proc.returncode == 99 and not run.breaches:
            run.breaches.append("k6 内置阈值未通过（退出码 99）")
        run.status = "failed" if run.breaches else "passed"
        run.note = output_tail[-800:] if run.breaches else "全部阈值达标"


def _run_lighthouse(run, cfg: dict) -> None:
    binary = find_lighthouse()
    if not binary:
        run.status = "skipped"
        run.note = ("未找到 Lighthouse：在 platform/tools/lighthouse 执行 npm i lighthouse，"
                    "或安装到 PATH，或设置 LIGHTHOUSE_BIN")
        return
    chrome = find_chrome()
    if not chrome:
        run.status = "skipped"
        run.note = "未找到 Chrome/Chromium（Lighthouse 需要）：设置 CHROME_PATH 或安装 Playwright 浏览器"
        return
    with tempfile.TemporaryDirectory(prefix="perf_lh_") as td:
        out_path = os.path.join(td, "report.json")
        env = dict(os.environ, CHROME_PATH=chrome)
        try:
            proc = subprocess.run(
                [binary, run.target_url, "--output=json", f"--output-path={out_path}",
                 "--quiet", "--only-categories=performance",
                 "--chrome-flags=--headless=new --no-sandbox --disable-gpu"],
                capture_output=True, text=True, timeout=180, env=env)
        except subprocess.TimeoutExpired:
            run.status = "error"
            run.note = "Lighthouse 执行超时（180s）"
            return
        if not os.path.exists(out_path):
            run.status = "error"
            run.note = "Lighthouse 未产出报告（退出码 " + str(proc.returncode) + "）：" + (proc.stderr or "")[-800:]
            return
        report = json.loads(Path(out_path).read_text(encoding="utf-8"))
        audits = report.get("audits", {})

        def num(key):
            return audits.get(key, {}).get("numericValue")

        score = round((report.get("categories", {}).get("performance", {}).get("score") or 0) * 100, 1)
        run.metrics = {
            "performance_score": score,
            "lcp_ms": num("largest-contentful-paint"),
            "cls": num("cumulative-layout-shift"),
            "tbt_ms": num("total-blocking-time"),
            "interactive_ms": num("interactive"),
        }
        if score < cfg["min_score"]:
            run.breaches.append(f"性能分 {score} 低于预算 {cfg['min_score']}")
        run.status = "failed" if run.breaches else "passed"
        run.note = "Lighthouse 预算达标" if not run.breaches else "性能分低于预算"


def run_perf_check(project, *, kind: str, target_url: str, config: dict | None = None, user=None):
    from .models import PerfRun
    cfg = _clamp_config(kind, config or {})
    run = PerfRun.objects.create(project=project, kind=kind, target_url=target_url,
                                 config=cfg, status="running", created_by=user)
    if not host_allowed(project, target_url):
        run.status = "skipped"
        run.note = ("目标不在授权白名单内：压测/预算只允许项目 allowed_hosts 中的域名"
                    "或本机/内网测试地址")
        run.save()
        return run
    if kind == "k6":
        _run_k6(run, cfg)
    else:
        _run_lighthouse(run, cfg)
    if run.status == "failed" and run.breaches:
        defect, _created = _create_perf_defect(project, run, user)
        run.defect = defect
    run.save()
    return run


def serialize(run) -> dict:
    return {
        "id": run.id, "kind": run.kind, "target_url": run.target_url, "config": run.config,
        "status": run.status, "metrics": run.metrics, "breaches": run.breaches,
        "note": run.note,
        "defect": {"id": run.defect.id, "code": run.defect.code} if run.defect_id else None,
        "created_at": run.created_at.isoformat() if run.created_at else None,
    }
