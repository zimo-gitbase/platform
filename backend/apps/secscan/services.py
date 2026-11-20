"""安全域（调研结论落地）：OWASP 分层组合的子集——
- DAST：ZAP 基线（经 ZAP 守护进程 REST API：接入 URL → 蜘蛛 → 被动扫描 → 告警），只打白名单目标；
- SAST：Semgrep CE（p/security-audit + p/secrets 规则集）；
- SCA：OSV-Scanner（依赖漏洞）；密钥：Gitleaks（发现只记位置与规则，绝不落库密钥原文）。
噪音治理：发现按指纹归一，与同项目同引擎的历史比对，只有「新增高危」自动建缺陷（标题去重）；
已知问题不重复建单。引擎缺失一律 skipped 并写明装法。
口径：扫描无发现 ≠ 安全——扫描器查不到业务逻辑缺陷与越权，这类问题仍要靠用例与人工评审。
"""
from __future__ import annotations
import hashlib
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

import requests as http_requests

from apps.projects.security_scan import host_allowed

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2, "info": 3}


def _tools_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "tools"


def _find(env_name: str, tool_sub: str, exe: str) -> str | None:
    from apps.core.engines import find_engine
    return find_engine(env_name, exe, tool_sub)


def find_semgrep():
    return _find("SEMGREP_BIN", "semgrep", "semgrep")


def find_osv():
    return _find("OSV_SCANNER_BIN", "osv-scanner", "osv-scanner")


def find_gitleaks():
    return _find("GITLEAKS_BIN", "gitleaks", "gitleaks")


def fingerprint(engine: str, rule: str, location: str, title: str) -> str:
    raw = f"{engine}|{rule}|{location}|{title}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _clean_text(value, limit: int) -> str:
    """引擎原始说明常带 HTML 标签（如 ZAP），入库前去标签、解实体、限长。"""
    if not value:
        return ""
    import html as _html
    import re as _re
    text = _re.sub(r"<[^>]+>", " ", str(value))
    text = _html.unescape(text)
    text = _re.sub(r"[ \t]+", " ", text).strip()
    return text[:limit]


def _finding(engine, rule, severity, title, location,
             description="", evidence="", solution="", reference=""):
    if severity not in SEVERITY_ORDER:
        severity = "info"
    return {"engine": engine, "rule": rule, "severity": severity, "title": title,
            "location": location,
            "description": _clean_text(description, 4000),
            "evidence": _clean_text(evidence, 1000),
            "solution": _clean_text(solution, 4000),
            "reference": _clean_text(reference, 2000),
            "fingerprint": fingerprint(engine, rule, location, title)}


# ---------------------------------------------------------------- Semgrep
def _run_semgrep(run, path: str) -> None:
    binary = find_semgrep()
    if not binary:
        run.status = "skipped"
        run.note = "未找到 Semgrep：pip install semgrep 或 brew install semgrep，或设置 SEMGREP_BIN"
        return
    proc = subprocess.run([binary, "scan", "--config", "p/security-audit", "--config", "p/secrets",
                           "--json", "--quiet", path],
                          capture_output=True, text=True, timeout=600)
    if proc.returncode not in (0, 1) or not proc.stdout.strip():
        run.status = "error"
        run.note = "Semgrep 执行失败（退出码 " + str(proc.returncode) + "）：" + (proc.stderr or "")[-800:]
        return
    data = json.loads(proc.stdout)
    sev_map = {"ERROR": "high", "WARNING": "medium", "INFO": "low"}
    for r in data.get("results", []):
        extra = r.get("extra", {})
        meta = extra.get("metadata", {}) or {}
        location = f"{r.get('path', '')}:{(r.get('start') or {}).get('line', '')}"
        refs = meta.get("references") or []
        # 不取 extra.lines 代码片段作证据：secrets 类规则的片段可能含密钥原文，与全平台「原文不落库」一致
        run.findings.append(_finding(
            "semgrep", r.get("check_id", ""),
            sev_map.get(extra.get("severity", ""), "medium"),
            (extra.get("message") or r.get("check_id", ""))[:200], location,
            description=extra.get("message") or "",
            evidence=f"命中位置 {location}，规则 {r.get('check_id', '')}；置信度 {meta.get('confidence', '')}、影响 {meta.get('impact', '')}",
            reference="\n".join(str(x) for x in refs[:5])))
    run.status = "completed"
    run.note = f"Semgrep 扫描完成（规则集 p/security-audit + p/secrets），发现 {len(run.findings)} 条"


# ---------------------------------------------------------------- OSV
def _osv_severity(vuln: dict) -> str:
    specific = (vuln.get("database_specific") or {}).get("severity", "")
    mapping = {"CRITICAL": "high", "HIGH": "high", "MODERATE": "medium", "MEDIUM": "medium", "LOW": "low"}
    if specific.upper() in mapping:
        return mapping[specific.upper()]
    for sev in vuln.get("severity", []):
        score = sev.get("score", "")
        if "/" in score:  # CVSS 向量，粗取基础分不可得时按中危
            return "medium"
    return "medium"


LOCKFILE_NAMES = ("package-lock.json", "yarn.lock", "pnpm-lock.yaml", "requirements.txt",
                  "Pipfile.lock", "poetry.lock", "go.mod", "Gemfile.lock", "composer.lock", "Cargo.lock")


def _find_lockfiles(root: str) -> list[str]:
    """在目标目录两层内找锁文件（跳过 node_modules/.git/隐藏目录）。
    OSV 的可靠用法是逐个锁文件判定；对整棵工作树递归扫描会遍历 node_modules，
    既慢又容易在符号链接/相对路径上失败（实测退出码 129）。"""
    found: list[str] = []
    base = Path(root)

    def scan_dir(d: Path) -> None:
        try:
            entries = sorted(d.iterdir())
        except OSError:
            return
        for e in entries:
            if e.is_file() and e.name in LOCKFILE_NAMES:
                found.append(str(e))

    scan_dir(base)
    try:
        for e in sorted(base.iterdir()):
            if e.is_dir() and e.name not in ("node_modules",) and not e.name.startswith("."):
                scan_dir(e)
    except OSError:
        pass
    return found[:10]


def _run_osv(run, path: str) -> None:
    binary = find_osv()
    if not binary:
        run.status = "skipped"
        run.note = ("未找到 OSV-Scanner：从 GitHub google/osv-scanner releases 下载二进制放 "
                    "platform/tools/osv-scanner/，或设置 OSV_SCANNER_BIN")
        return
    lockfiles = _find_lockfiles(path)
    if not lockfiles:
        run.status = "completed"
        run.note = ("目标目录两层内未发现锁文件（package-lock.json / requirements.txt 等）："
                    "OSV 只对锁文件做依赖漏洞判定，本次无可扫对象")
        return
    # 子命令形态随大版本不同：1.x 是 `scan --lockfile`，2.x 是 `scan source --lockfile`
    version_out = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=30).stdout
    is_v2 = "version: 2" in version_out or "osv-scanner 2" in version_out
    for lf in lockfiles:
        args = [binary, "scan"] + (["source"] if is_v2 else []) + ["--lockfile", lf, "--format", "json"]
        proc = subprocess.run(args, capture_output=True, text=True, timeout=300)
        if proc.returncode not in (0, 1) or not proc.stdout.strip():
            run.status = "error"
            run.note = (f"OSV-Scanner 扫描 {lf} 失败（退出码 " + str(proc.returncode) + "）："
                        + (proc.stderr or "")[-600:])
            return
        data = json.loads(proc.stdout)
        for result in data.get("results", []):
            source = (result.get("source") or {}).get("path", "") or lf
            for pkg in result.get("packages", []):
                package = pkg.get("package", {})
                label = f"{package.get('name', '')}@{package.get('version', '')}（{package.get('ecosystem', '')}）"
                for vuln in pkg.get("vulnerabilities", []):
                    fixed_versions = []
                    for aff in vuln.get("affected", []) or []:
                        for rng in aff.get("ranges", []) or []:
                            for ev in rng.get("events", []) or []:
                                if ev.get("fixed"):
                                    fixed_versions.append(str(ev["fixed"]))
                    refs = [str(r.get("url", "")) for r in (vuln.get("references") or []) if r.get("url")]
                    aliases = vuln.get("aliases") or []
                    desc = vuln.get("details") or vuln.get("summary") or ""
                    if aliases:
                        desc = "别名：" + "、".join(str(a) for a in aliases) + "\n" + desc
                    solution = ""
                    if fixed_versions:
                        solution = (f"将 {package.get('name', '')} 升级到 {max(fixed_versions)} 或更高版本"
                                    f"（已知修复版本：{'、'.join(sorted(set(fixed_versions)))}），并回归验证兼容性")
                    run.findings.append(_finding(
                        "osv", vuln.get("id", ""), _osv_severity(vuln),
                        (vuln.get("summary") or vuln.get("id", ""))[:200],
                        f"{source} · {label}",
                        description=desc,
                        evidence=f"锁文件 {source} 中 {label} 命中漏洞 {vuln.get('id', '')}",
                        solution=solution,
                        reference="\n".join(refs[:5])))
    run.status = "completed"
    run.note = f"OSV-Scanner 扫描完成（锁文件 {len(lockfiles)} 个），发现 {len(run.findings)} 条依赖漏洞"


# ---------------------------------------------------------------- Gitleaks
def _run_gitleaks(run, path: str) -> None:
    binary = find_gitleaks()
    if not binary:
        run.status = "skipped"
        run.note = ("未找到 Gitleaks：从 GitHub gitleaks/gitleaks releases 下载二进制放 "
                    "platform/tools/gitleaks/，或设置 GITLEAKS_BIN")
        return
    with tempfile.TemporaryDirectory(prefix="sec_gl_") as td:
        report = os.path.join(td, "report.json")
        proc = subprocess.run([binary, "detect", "--source", path, "--no-git", "--redact",
                               "--report-format", "json", "--report-path", report,
                               "--exit-code", "0"],
                              capture_output=True, text=True, timeout=600)
        if proc.returncode != 0:
            run.status = "error"
            run.note = "Gitleaks 执行失败（退出码 " + str(proc.returncode) + "）：" + (proc.stderr or "")[-800:]
            return
        items = []
        if os.path.exists(report):
            items = json.loads(Path(report).read_text(encoding="utf-8") or "[]")
        for it in items:
            # 只记规则与位置，绝不保存 Secret/Match 原文
            location = f"{it.get('File', '')}:{it.get('StartLine', '')}"
            run.findings.append(_finding(
                "gitleaks", it.get("RuleID", ""), "high",
                (it.get("Description") or it.get("RuleID", ""))[:200], location,
                description=it.get("Description") or "",
                evidence=f"文件 {location} 命中规则 {it.get('RuleID', '')}（密钥原文已按策略打码、不落库）",
                solution="立即轮换/吊销该密钥，改为环境变量或密钥管理服务注入，并从代码与版本历史中清除；平台不保存原文，需到源码位置人工核对确认"))
    run.status = "completed"
    run.note = f"Gitleaks 扫描完成，发现 {len(run.findings)} 处疑似密钥泄露（原文不落库）"


# ---------------------------------------------------------------- ZAP
def _zap_base() -> str:
    return os.environ.get("ZAP_URL", "http://127.0.0.1:8090").rstrip("/")


def _zap_get(base: str, path: str, **params) -> dict:
    if os.environ.get("ZAP_API_KEY"):
        params["apikey"] = os.environ["ZAP_API_KEY"]
    resp = http_requests.get(f"{base}{path}", params=params, timeout=10)
    resp.raise_for_status()
    return resp.json()


def _run_zap(run, url: str) -> None:
    base = _zap_base()
    try:
        _zap_get(base, "/JSON/core/view/version")
    except Exception:
        run.status = "skipped"
        run.note = ("ZAP 守护进程不可达（" + base + "）：请先启动 ZAP——"
                    "docker run -d -p 8090:8090 ghcr.io/zaproxy/zaproxy:stable zap.sh -daemon -port 8090 -host 0.0.0.0 "
                    "-config api.disablekey=true -config 'api.addrs.addr.name=.*' -config api.addrs.addr.regex=true"
                    "（必须带 api.addrs 放行：宿主机请求经 Docker 网关进入，默认只许 127.0.0.1 会被 ZAP 拒绝并断开），"
                    "或用桌面版以守护模式运行；守护地址可用 ZAP_URL 配置")
        return
    try:
        _zap_get(base, "/JSON/core/action/accessUrl", url=url)
        scan = _zap_get(base, "/JSON/spider/action/scan", url=url)
        scan_id = scan.get("scan")
        for _ in range(60):
            status = _zap_get(base, "/JSON/spider/view/status", scanId=scan_id)
            if str(status.get("status")) == "100":
                break
            time.sleep(2)
        for _ in range(60):
            left = _zap_get(base, "/JSON/pscan/view/recordsToScan")
            if str(left.get("recordsToScan")) == "0":
                break
            time.sleep(2)
        alerts = _zap_get(base, "/JSON/core/view/alerts", baseurl=url).get("alerts", [])
        risk_map = {"High": "high", "Medium": "medium", "Low": "low", "Informational": "info"}
        for a in alerts:
            evidence_parts = []
            if a.get("param"):
                evidence_parts.append("参数：" + str(a["param"]))
            if a.get("evidence"):
                evidence_parts.append("证据：" + str(a["evidence"]))
            if a.get("attack"):
                evidence_parts.append("攻击串：" + str(a["attack"]))
            reference = a.get("reference") or ""
            if a.get("cweid") and str(a["cweid"]) not in ("-1", "0"):
                reference = (reference + "\n" if reference else "") + f"CWE-{a['cweid']}"
            run.findings.append(_finding(
                "zap", str(a.get("pluginId", "")),
                risk_map.get(a.get("risk", ""), "info"),
                (a.get("alert") or "")[:200], a.get("url", ""),
                description=a.get("description") or "",
                evidence="；".join(evidence_parts),
                solution=a.get("solution") or "",
                reference=reference))
        run.status = "completed"
        run.note = f"ZAP 基线扫描完成（蜘蛛+被动扫描），告警 {len(run.findings)} 条"
    except Exception as exc:
        run.status = "error"
        run.note = f"ZAP 扫描过程出错：{exc}"


# ---------------------------------------------------------------- 编排
def _aggregate_key(finding: dict) -> tuple:
    """缺陷风暴治理：同类发现聚合为一个缺陷的分组键。
    osv 按（漏洞 ID，包名）聚合——同一漏洞打中多个包仍是同一修复动作；
    gitleaks 按规则聚合（不同文件只是不同位置）；其余引擎按（规则，位置）。"""
    engine = finding.get("engine", "")
    rule = finding.get("rule", "")
    if engine == "osv":
        loc = finding.get("location", "")
        # location 形如 "<锁文件> · name@version（ecosystem）"，取包 label 的 name 部分
        label = loc.split("·")[-1].strip() if "·" in loc else loc
        pkg = label.split("@")[0].strip() if "@" in label else label
        return (engine, rule, pkg)
    if engine == "gitleaks":
        return (engine, rule, "")
    return (engine, rule, finding.get("location", ""))


def _create_security_defect(project, finding, user, group_locations=None,
                            group_count: int = 1, group_label: str | None = None):
    """单条建单（group 参数为空时与旧行为一致）；聚合建单时传 group_*：
    标题为「[安全] <rule>（<组标签>，共 N 处）」，描述列出组内全部位置（最多 20 条）。"""
    from apps.defects.models import Defect, DefectVersion
    from apps.defects.services import _next_code
    if group_locations is not None:
        label = group_label or finding.get("rule", "")
        title = f"[安全] {finding['rule']}（{label}，共 {group_count} 处）"[:300]
        # 聚合去重按「规则+组标签」：同一组复扫时数量变了也不重复建单
        prefix = f"[安全] {finding['rule']}（{label}，共 "
        existing = Defect.objects.filter(project=project, title__startswith=prefix).exclude(
            status__in=["closed", "verified"]).first()
        if existing is not None:
            return existing, False
    else:
        title = f"[安全] {finding['title']}（{finding['location']}）"[:300]
        existing = Defect.objects.filter(project=project, title=title).exclude(
            status__in=["closed", "verified"]).first()
        if existing is not None:
            return existing, False
    defect = Defect.objects.create(project=project, code=_next_code(project), title=title,
                                   severity="critical", reporter=user, current_version=1,
                                   source="security")
    description = (f"安全扫描（{finding['engine']}）新增高危发现。\n规则：{finding['rule']}\n")
    if group_locations is not None:
        lines = [f"位置（共 {group_count} 处）："]
        for loc in list(group_locations)[:20]:
            lines.append(f"- {loc}")
        if group_count > 20:
            lines.append(f"等共 {group_count} 处")
        description += "\n".join(lines) + f"\n标题：{finding['title']}"
    else:
        description += (f"位置：{finding['location']}\n标题：{finding['title']}")
    if finding.get("description"):
        description += f"\n\n【问题说明】{finding['description']}"
    if finding.get("evidence"):
        description += f"\n\n【检测依据】{finding['evidence']}"
    if finding.get("solution"):
        description += f"\n\n【解决建议】{finding['solution']}"
    if finding.get("reference"):
        description += f"\n\n【参考】{finding['reference']}"
    description += "\n\n说明：仅「本次相对历史新增」的高危会自动建单；处置后请复扫确认。"
    DefectVersion.objects.create(
        defect=defect, version_no=1, status_snapshot="new", created_by=user,
        description=description,
        reproduce_steps=[f"运行 {finding['engine']} 扫描", "查看 findings 中该指纹条目", "按规则修复后复扫"])
    return defect, True


def _auto_create_defects(project, new_high: list[dict], user) -> list[str]:
    """新增高危聚合建单：按 _aggregate_key 分组，每组一个缺陷；
    每建一个记一笔审计（defect.auto_create）。返回新建缺陷编号列表。"""
    from apps.core.audit import log_audit
    groups: dict[tuple, list[dict]] = {}
    order: list[tuple] = []
    for f in new_high:
        key = _aggregate_key(f)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(f)
    codes: list[str] = []
    for key in order:
        items = groups[key]
        engine, rule, third = key
        if engine == "osv":
            label = third or rule
        elif engine == "gitleaks":
            label = rule
        else:
            label = items[0].get("location", "") or rule
        locations = [it.get("location", "") for it in items]
        defect, created = _create_security_defect(
            project, items[0], user, group_locations=locations,
            group_count=len(items), group_label=label)
        if created:
            codes.append(defect.code)
            log_audit(user, "defect.auto_create", "defect", defect.id,
                      {"project_id": project.id, "engine": engine,
                       "group_key": list(key), "count": len(items)})
    return codes


def ignore_findings(project, fingerprints, user=None) -> dict:
    """批量忽略：把指纹合并进对应引擎的 SecBaseline.keys，之后运行不再算新增。
    指纹本身不含引擎信息，先查最近 20 次运行的 findings 找归属，找不到的归入 "manual" 基线行。"""
    from apps.core.audit import log_audit
    from .models import SecBaseline, SecurityRun
    fps = sorted({str(f) for f in (fingerprints or []) if f})
    if not fps:
        return {"ignored": 0}
    fp_engine: dict[str, str] = {}
    for run in SecurityRun.objects.filter(project=project).order_by("-created_at")[:20]:
        for f in (run.findings or []):
            fp = f.get("fingerprint")
            if fp in fps and fp not in fp_engine:
                fp_engine[fp] = run.engine
    by_engine: dict[str, list[str]] = {}
    for fp in fps:
        by_engine.setdefault(fp_engine.get(fp, "manual"), []).append(fp)
    for engine, keys in by_engine.items():
        base, _ = SecBaseline.objects.get_or_create(
            project=project, engine=engine, defaults={"keys": [], "updated_by": user})
        merged = list(dict.fromkeys(list(base.keys or []) + keys))
        if len(merged) != len(base.keys or []):
            base.keys = merged
            base.updated_by = user
            base.save(update_fields=["keys", "updated_by", "updated_at"])
    log_audit(user, "security.baseline_ignore", "project", project.id,
              {"project_id": project.id, "fingerprints": len(fps)})
    return {"ignored": len(fps)}


def find_nuclei() -> str | None:
    return _find("NUCLEI_BIN", "nuclei", "nuclei")


def _nuclei_templates() -> str | None:
    if os.environ.get("NUCLEI_TEMPLATES"):
        p = Path(os.environ["NUCLEI_TEMPLATES"])
        return str(p) if p.is_dir() else None
    for cand in (Path.home() / "nuclei-templates", _tools_dir() / "nuclei" / "templates"):
        if cand.is_dir():
            return str(cand)
    return None


def _run_nuclei(run, url: str) -> None:
    """Nuclei 受控模板扫描（安全域 C）：只用 exposure/misconfig/config/exposed-panel
    四类标签的模板、限速 30/s、单请求 5s 超时——不跑全量模板库、不做漏洞利用类模板。"""
    binary = find_nuclei()
    if not binary:
        run.status = "skipped"
        run.note = ("未找到 Nuclei：从 GitHub projectdiscovery/nuclei releases 下载二进制放 "
                    "platform/tools/nuclei/，或设置 NUCLEI_BIN")
        return
    templates = _nuclei_templates()
    if not templates:
        run.status = "skipped"
        run.note = ("未找到 Nuclei 模板库：先运行一次 nuclei -update-templates 下载模板，"
                    "或把模板目录放 platform/tools/nuclei/templates，或设置 NUCLEI_TEMPLATES")
        return
    args = [binary, "-u", url, "-t", templates,
            "-tags", "exposure,misconfig,config,exposed-panel",
            "-rl", "30", "-timeout", "5", "-jsonl", "-silent", "-nc", "-duc"]
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        run.status = "error"
        run.note = "Nuclei 扫描超时（600s）：目标过大或模板过多，请缩小目标范围后重试"
        return
    sev_map = {"critical": "high", "high": "high", "medium": "medium", "low": "low", "info": "info"}
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        info = obj.get("info") or {}
        refs = info.get("reference") or []
        classification = info.get("classification") or {}
        reference = "\n".join(str(x) for x in refs[:5])
        if classification.get("cwe-id"):
            reference = (reference + "\n" if reference else "") + str(classification["cwe-id"]).upper()
        run.findings.append(_finding(
            "nuclei", obj.get("template-id") or obj.get("template_id") or "",
            sev_map.get(str(info.get("severity", "")).lower(), "info"),
            (info.get("name") or obj.get("template-id") or "")[:200],
            obj.get("matched-at") or obj.get("host") or url,
            description=info.get("description") or "",
            evidence=obj.get("curl-command") or (("匹配器：" + str(obj["matcher-name"])) if obj.get("matcher-name") else ""),
            solution=info.get("remediation") or "",
            reference=reference))
    run.status = "completed"
    run.note = f"Nuclei 受控模板扫描完成（标签 exposure/misconfig/config/exposed-panel），发现 {len(run.findings)} 条"


def baseline_keys(project, engine: str) -> set:
    from .models import SecBaseline
    base = SecBaseline.objects.filter(project=project, engine=engine).first()
    return set(base.keys or []) if base else set()


def set_baseline(project, engine: str, user=None) -> int:
    """把该引擎最近一次完成运行的全部发现指纹设为基线，返回条数；无完成运行返回 -1。"""
    from .models import SecurityRun, SecBaseline
    latest = SecurityRun.objects.filter(project=project, engine=engine, status="completed").first()
    if latest is None:
        return -1
    keys = sorted({f.get("fingerprint") for f in (latest.findings or []) if f.get("fingerprint")})
    SecBaseline.objects.update_or_create(project=project, engine=engine,
                                         defaults={"keys": keys, "updated_by": user})
    return len(keys)


def baselines_summary(project) -> dict:
    from .models import SecBaseline
    return {b.engine: {"count": len(b.keys or []),
                       "updated_at": b.updated_at.isoformat() if b.updated_at else None}
            for b in SecBaseline.objects.filter(project=project)}


def run_security_scan(project, *, engine: str, target: str, user=None):
    from .models import SecurityRun
    run = SecurityRun.objects.create(project=project, engine=engine, target=target,
                                     status="running", created_by=user)
    if engine in ("zap", "nuclei"):
        if not host_allowed(project, target):
            run.status = "skipped"
            run.note = "目标不在授权白名单内：DAST 只允许项目 allowed_hosts 中的域名或本机/内网测试地址"
            run.save()
            return run
        {"zap": _run_zap, "nuclei": _run_nuclei}[engine](run, target)
    else:
        if not Path(target).is_dir():
            run.status = "error"
            run.note = f"源码目录不存在（路径是后端所在机器上的目录）：{target}"
            run.save()
            return run
        {"semgrep": _run_semgrep, "osv": _run_osv, "gitleaks": _run_gitleaks}[engine](run, target)
    run.findings.sort(key=lambda f: SEVERITY_ORDER.get(f["severity"], 9))
    if run.status == "completed":
        previous = baseline_keys(project, engine)
        for old in SecurityRun.objects.filter(project=project, engine=engine,
                                              status="completed").exclude(id=run.id):
            previous.update(f.get("fingerprint") for f in (old.findings or []))
        new_high = []
        for f in run.findings:
            if f["fingerprint"] not in previous:
                run.new_finding_keys.append(f["fingerprint"])
                if f["severity"] == "high":
                    new_high.append(f)
        codes = _auto_create_defects(project, new_high, user)
        run.defect_codes.extend(codes)
        if new_high:
            run.note += f"；其中新增高危 {len(new_high)} 条（聚合为 {len(codes)} 个缺陷）"
        if len(new_high) >= 10:
            # SecurityRun 模型无 summary 字段，阈值告警只写 note（见验收修复 C 组汇报）
            run.note += "；高危新增 >=10 条，已触发阈值告警（请优先处理聚合缺陷）"
    run.save()
    return run


def serialize(run) -> dict:
    base = baseline_keys(run.project, run.engine)
    findings = [{**f, "baselined": f.get("fingerprint") in base} for f in run.findings]
    return {
        "id": run.id, "engine": run.engine, "target": run.target, "status": run.status,
        "findings": findings, "new_finding_keys": run.new_finding_keys,
        "defect_codes": run.defect_codes, "note": run.note,
        "counts": {sev: sum(1 for f in run.findings if f["severity"] == sev)
                   for sev in ("high", "medium", "low", "info")},
        "ai_summary": run.ai_summary, "ai_model": run.ai_model,
        "ai_analyzed_at": run.ai_analyzed_at.isoformat() if run.ai_analyzed_at else None,
        "created_at": run.created_at.isoformat() if run.created_at else None,
    }
