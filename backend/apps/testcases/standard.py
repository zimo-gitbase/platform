"""用例书写规范（平台内统一）。

规范：标题 = `<被测对象> · <场景/条件> · <可观察预期>`，用「 · 」分隔三段；
每条用例必须有：前置条件、步骤（操作 + 预期）、优先级；作者由创建人记录。

任何入口（手工、接口发现、需求生成、AI、覆盖补齐、历史数据修正）都走这里，
避免再出现「标题只有一个 lyric」这种不可执行、不可评审的用例。
"""
from __future__ import annotations

SEP = " · "
SCENARIO_WORDS = ("异常", "边界", "权限", "越权", "登录", "失败", "空", "超长", "并发", "重复")
ERROR_WORDS = ("异常", "边界", "权限", "越权", "失败", "空输入", "空值", "为空", "超长", "重复")

DEFAULT_EXPECT = {
    "api": "返回 2xx 且响应结构符合契约",
    "ui": "页面表现与预期一致",
    "app": "客户端行为与预期一致",
    "other": "结果与预期一致",
}

DEFAULT_PRECOND = {
    "api": "被测服务可访问；已准备可用测试账号与基础数据",
    "ui": "浏览器可用；测试账号已登录；被测页面可访问",
    "app": "测试设备已安装最新包；测试账号可登录",
    "other": "环境与测试数据已就绪",
}


def compose_title(subject: str, scenario: str, expected: str) -> str:
    parts = [str(subject).strip(), str(scenario).strip(), str(expected).strip()]
    parts = [p.replace(SEP.strip(), "-") for p in parts if p]
    return SEP.join(parts)[:300]


def is_compliant_title(title: str) -> bool:
    parts = [p.strip() for p in (title or "").split(SEP.strip())]
    return len(parts) >= 3 and all(parts[:3])


def _scenario_of(title: str) -> str:
    for word in SCENARIO_WORDS:
        if word in (title or ""):
            return {"异常": "异常输入", "边界": "边界值", "权限": "无权限访问",
                    "越权": "越权访问", "登录": "正常登录", "失败": "失败路径",
                    "空输入": "空输入", "空值": "空值", "为空": "空值", "超长": "超长输入",
                    "并发": "并发请求", "重复": "重复提交"}.get(word, word)
    return "正常流程"


def normalize_title(title: str, kind: str = "api", subject: str = "") -> str:
    """已经是三段式就保留；否则补成三段式（subject 优先，其次原标题）。"""
    if is_compliant_title(title):
        return title.strip()
    subject_text = (subject or title or "").strip() or "未命名用例"
    scenario = _scenario_of(title)
    expected = DEFAULT_EXPECT.get(kind, DEFAULT_EXPECT["other"])
    if any(w in (title or "") for w in ERROR_WORDS):
        expected = "返回明确错误与提示，且不出现 5xx" if kind == "api" else "给出明确提示且状态可恢复"
    return compose_title(subject_text, scenario, expected)


def normalize_steps(steps, kind: str = "api") -> list[dict]:
    out = []
    for item in steps or []:
        if not isinstance(item, dict):
            continue
        action = (item.get("action") or item.get("step") or "").strip()
        expected = (item.get("expected") or item.get("expect") or "").strip()
        if not action and not expected:
            continue
        if not action:
            action = "执行上一步操作"
        if not expected:
            expected = "结果符合预期"
        out.append({"action": action, "expected": expected})
    if not out:
        out = [{"action": "按用例标题描述的路径执行一次", "expected": "结果与预期一致"}]
    return out


def infer_priority(title: str, kind: str = "api") -> str:
    text = title or ""
    if any(w in text for w in ("主流程", "核心", "支付", "登录", "正常")):
        return "P0"
    if any(w in text for w in ("异常", "边界", "失败", "超时")):
        return "P1"
    if any(w in text for w in ("权限", "越权", "兼容")):
        return "P2"
    return "P2"


def normalize_case(title: str, kind: str = "api", *, steps=None, preconditions: str = "",
                   priority: str | None = None, subject: str = "") -> dict:
    kind = kind if kind in DEFAULT_EXPECT else "other"
    return {
        "title": normalize_title(title, kind, subject=subject),
        "steps": normalize_steps(steps, kind),
        "preconditions": (preconditions or "").strip() or DEFAULT_PRECOND[kind],
        "priority": priority if priority in ("P0", "P1", "P2", "P3") else infer_priority(title, kind),
    }
