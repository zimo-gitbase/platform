"""能力自查/校准：把"平台对本项目能做什么、缺什么、下一步"汇总成一张表。

来源全部是已有事实：知识库（需求/接口/表/元素/代码地图）、技术栈画像与能力矩阵、
执行环境检测（本机驱动 + Appium/TS 执行服务连通性）。不臆造能力。
"""
from __future__ import annotations

STATUS_LABEL = {"supported": "已支持", "partial": "部分支持", "missing": "缺口"}


def _row(area: str, name: str, status: str, detail: str, next_action: str = "",
         evidence: dict | None = None) -> dict:
    return {"area": area, "name": name, "status": status,
            "status_label": STATUS_LABEL.get(status, status),
            "detail": detail, "next_action": next_action, "evidence": evidence or {}}


def audit(project, *, include_env: bool = True) -> dict:
    from .knowledge import latest
    from .capabilities import evaluate

    snap = latest(project)
    if snap is None:
        return {"has_knowledge": False, "rows": [],
                "summary": {"supported": 0, "partial": 0, "missing": 0, "total": 0},
                "next_actions": ["先构建项目知识库：知识页 → 立即构建"],
                "note": "尚未构建知识库，无法自评"}
    sec = snap.sections or {}
    profile = sec.get("stack_profile") or {}
    matrix = sec.get("capability_matrix") or evaluate(profile)
    rows: list[dict] = []

    def count(area, name, n, unit, min_ok=1, next_action="", evidence=None):
        rows.append(_row(area, name, "supported" if n >= min_ok else "missing",
                         f"{n} {unit}", "" if n >= min_ok else next_action, evidence))

    count("知识资产", "需求", len(sec.get("requirements") or []), "条", 1,
          "导入需求文档，或先做接口发现")
    count("知识资产", "接口", len(sec.get("apis") or []), "个", 1,
          "做接口发现（OpenAPI/源码扫描）")
    count("知识资产", "数据模型", len(sec.get("data_model") or []), "张表", 1,
          "配置数据库 DSN 或提供 SQL/Prisma/Django models 后重建知识库",
          {"source": (sec.get("sources") or {}).get("schema_from") if isinstance(sec.get("sources"), dict) else ""})
    code_map = sec.get("code_map") or {}
    count("知识资产", "代码地图", int(code_map.get("files") or 0), "个文件", 1,
          "在重建知识库时填代码目录")
    elements = sec.get("elements") or {}
    count("知识资产", "元素库", int(elements.get("element_count") or 0), "个元素", 1,
          "在元素库做 Web 元素采集（UI 用例需要）")

    # 执行能力
    rows.append(_row("执行能力", "接口执行", "supported",
                     "pytest + requests，可用", ""))
    ts_ok, ts_detail = False, "未配置 EXECUTOR_TS_URL"
    try:
        import os
        import requests
        url = (os.environ.get("EXECUTOR_TS_URL") or "http://127.0.0.1:8931").rstrip("/")
        if url:
            resp = requests.get(url + "/health", timeout=2)
            ts_ok = resp.status_code < 500
            ts_detail = f"TS 执行服务 {url} → HTTP {resp.status_code}"
        else:
            ts_detail = "TS 执行服务默认地址 127.0.0.1:8931 不可达"
    except Exception as exc:
        ts_detail = f"TS 执行服务不可达：{str(exc)[:120]}"
    rows.append(_row("执行能力", "Web/TS 执行", "supported" if ts_ok else "partial",
                     ts_detail, "" if ts_ok else "启动 runner 并配置 EXECUTOR_TS_URL"))

    from apps.executions.drivers import driver_for
    mac = driver_for("macos")
    mac_ok, mac_reason = (mac.available() if mac else (False, "无驱动"))
    rows.append(_row("执行能力", "macOS 桌面", "supported" if mac_ok else "missing",
                     mac_reason or "osascript 可用",
                     "" if mac_ok else "在 Mac 执行机授权辅助功能/屏幕录制"))

    appium_ok, appium_detail = False, "未配置 APPIUM_URL"
    try:
        import os
        from apps.executions.appium import AppiumDriver
        appium_ok, appium_detail = AppiumDriver().available(
            {"appium_url": os.environ.get("APPIUM_URL", "")})
    except Exception as exc:
        appium_detail = str(exc)[:120]
    rows.append(_row("执行能力", "移动/Windows（Appium）", "supported" if appium_ok else "missing",
                     appium_detail or "Appium 可连接",
                     "" if appium_ok else "部署 Appium + 对应驱动（UiAutomator2/XCUITest/Windows）"))

    # 能力矩阵：数据库/队列/缓存/定时任务/平台
    for item in matrix.get("supported") or []:
        rows.append(_row("适配能力", f"{item['capability_label']} · {item['tech']}", "supported",
                         f"适配器 {item['adapter']}",
                         evidence={"scope": item.get("scope")}))
    exec_platforms = {"desktop", "android", "ios", "windows"}
    for item in matrix.get("gaps") or []:
        if item.get("capability") == "platform" and item.get("tech") in exec_platforms:
            # 执行能力区已按真实驱动给出状态，避免重复报缺口
            continue
        rows.append(_row("适配能力", f"{item['capability_label']} · {item['tech']}", "missing",
                         "没有适配器，平台会明确报不支持",
                         "接入对应协议适配器，或改用已支持技术栈",
                         evidence={"scope": item.get("scope")}))

    # 安全/覆盖/闭环（信息项，不参与分数）
    history = sec.get("history") or {}
    rows.append(_row("质量闭环", "用例", "supported" if history.get("testcases") else "partial",
                     f"{history.get('testcases', 0)} 条；执行 {history.get('executions', 0)} 次",
                     "" if history.get("testcases") else "生成用例并执行，闭环才有数据"))
    gate = sec.get("gate") or {}
    rows.append(_row("质量闭环", "发布门禁", "supported" if gate else "partial",
                     "已配置门禁" if gate else "未配置门禁",
                     "" if gate else "在质量结论里配置门禁（覆盖率/失败率/阻断缺陷）"))

    if include_env:
        try:
            from apps.executions.envcheck import check_all
            env = check_all()
            avail = [p["label"] for p in env.get("platforms") or [] if p.get("available")]
            rows.append(_row("执行环境", "本机检测", "supported" if avail else "missing",
                             "可用：" + "、".join(avail) if avail else "本机没有可用执行平台",
                             "" if avail else "打开「环境准备」按提示安装"))
        except Exception as exc:
            rows.append(_row("执行环境", "本机检测", "partial",
                             f"检测失败：{str(exc)[:120]}", "手动打开「环境准备」复检"))

    summary = {"supported": sum(1 for r in rows if r["status"] == "supported"),
               "partial": sum(1 for r in rows if r["status"] == "partial"),
               "missing": sum(1 for r in rows if r["status"] == "missing")}
    summary["total"] = len(rows)
    summary["score"] = round(summary["supported"] / summary["total"] * 100, 1) if summary["total"] else 0
    next_actions = [f"{r['name']}：{r['next_action']}" for r in rows
                    if r["status"] in ("missing", "partial") and r["next_action"]]
    return {"has_knowledge": True, "rows": rows, "summary": summary,
            "next_actions": next_actions[:12],
            "built_at": snap.created_at.isoformat(),
            "note": ""}


def capability_audit_view(request, project_id: int):
    from django.shortcuts import get_object_or_404
    from apps.core.api import ok
    from .models import Project
    project = get_object_or_404(Project, id=project_id)
    return ok(audit(project))
