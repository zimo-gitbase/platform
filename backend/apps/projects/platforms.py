"""需求 ↔ 平台识别，用于跨平台用例适配。"""
from __future__ import annotations

KEYWORDS = {
    "macos": ("macos", "mac os", "mac", "dmg", "osx"),
    "windows": ("windows", "win32", "exe", "msi"),
    "android": ("android", "安卓", "apk", "google play"),
    "ios": ("ios", "iphone", "苹果手机", "app store"),
    "pad": ("ipad", "平板", "横屏", "分屏"),
    "desktop": ("桌面", "客户端", "安装包"),
    "web": ("web", "网页", "浏览器", "前端", "h5"),
    "api": ("接口", "api", "服务端", "后端", "http"),
}


def _supported(platforms: list[str]) -> list[str]:
    if not platforms:
        return []
    from apps.executions.drivers import available_platforms
    exec_ok = {"web", "api"} | available_platforms()
    return [p for p in platforms if p in exec_ok]


def requirement_platforms(text: str) -> list[str]:
    text = (text or "").lower()
    hits = []
    for platform, words in KEYWORDS.items():
        if any(w in text for w in words):
            hits.append(platform)
    return hits


def project_platforms(project) -> list[str]:
    from . import knowledge
    snap = knowledge.latest(project)
    if snap:
        profile = (snap.sections or {}).get("stack_profile") or {}
        platforms = [p for p in (profile.get("platforms") or []) if p]
        if platforms:
            # web 与 api 都视为可执行平台
            return platforms
    return []


def platform_plan(project, requirement) -> dict:
    """返回 {platforms, supported, unsupported, evidence}。

    - 需求文本命中的平台优先；
    - 未命中时按项目平台兜底；再不行按 api 处理；
    - 只有 web/api 视为当前可执行，其余明确标记不支持。
    """
    body = f"{getattr(requirement, 'title', '')}\n"
    try:
        version = requirement.versions.get(version_no=requirement.current_version)
        body += version.content or ""
    except Exception:
        pass
    own = requirement_platforms(body)
    proj = project_platforms(project)
    if own:
        platforms = own
        basis = "需求文本命中"
    elif proj:
        platforms = proj
        basis = "项目技术栈"
    else:
        platforms = ["api"]
        basis = "默认按接口"
    supported = _supported(platforms)
    unsupported = [p for p in platforms if p not in supported]
    return {"platforms": platforms, "supported": supported,
            "unsupported": unsupported, "basis": basis, "project_platforms": proj}


def infer_test_type(text: str) -> str:
    t = (text or "")
    if any(w in t for w in ("性能", "压测", "并发", "响应时间", "吞吐")):
        return "性能"
    if any(w in t for w in ("安全", "越权", "注入", "加密", "鉴权", "权限")):
        return "安全"
    if any(w in t for w in ("兼容", "浏览器", "机型", "版本", "分辨率", "适配")):
        return "兼容"
    if any(w in t for w in ("安装", "升级", "卸载", "迁移")):
        return "安装升级"
    if any(w in t for w in ("可用性", "无障碍", "易用", "提示", "引导")):
        return "易用性"
    if any(w in t for w in ("恢复", "重试", "容错", "故障", "降级")):
        return "可靠性"
    return "功能"
