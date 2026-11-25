import re
from dataclasses import dataclass
from typing import Any

# 半开放沙箱：默认只读不删，以下模式判定为高危操作
_HIGH_RISK_CMD_PATTERNS = re.compile(
    r"\b(rm|rmdir|unlink|del|mkfs|dd|chmod|chown|kill|pkill|shutdown|reboot|git\s+reset|git\s+push\s+-f)\b",
    re.IGNORECASE,
)

HIGH_RISK_TOOLS = {
    "run_steady_state_chaos": {
        "impact": "将向目标服务注入网络延迟或故障，可能短暂影响被测环境可用性。",
        "consequence_if_denied": "跳过故障演练阶段，无法验证系统在异常下的稳态回归能力。",
    },
    "run_k6_perf": {
        "impact": "将向目标服务发起并发压测流量，可能推高被测服务 CPU/内存负载。",
        "consequence_if_denied": "跳过性能压测阶段，无法获取 P95/P99 与错误率基线。",
    },
    "run_local_cmd_write": {
        "impact": "将在本地工作区执行包含写/删/改配置的命令，可能变更本地文件或环境状态。",
        "consequence_if_denied": "拦截该命令执行，保持本地工作区只读安全状态。",
    },
}


@dataclass
class AuthPolicy:
    mode: str = "step"  # "step" (关键节点确认) | "grant_all" (本次任务全权授权)
    granted_all: bool = False
    approved_steps: set[str] | None = None


def classify_tool_risk(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    """
    半开放沙箱风险判定：
    - 非高危：自动执行
    - 高危：返回具体操作、影响与不授权后果，等待用户授权
    """
    if tool_name == "run_local_cmd":
        cmd = str(args.get("command") or "")
        if _HIGH_RISK_CMD_PATTERNS.search(cmd):
            meta = HIGH_RISK_TOOLS["run_local_cmd_write"]
            return {
                "high_risk": True,
                "operation": f"执行本地高危命令: `{cmd}`",
                "impact": meta["impact"],
                "consequence_if_denied": meta["consequence_if_denied"],
            }
        return {"high_risk": False}

    if tool_name in HIGH_RISK_TOOLS:
        meta = HIGH_RISK_TOOLS[tool_name]
        return {
            "high_risk": True,
            "operation": f"调用高危工具 `{tool_name}` (参数: {args})",
            "impact": meta["impact"],
            "consequence_if_denied": meta["consequence_if_denied"],
        }

    return {"high_risk": False}
