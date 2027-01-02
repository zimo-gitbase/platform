import difflib
import pathlib
import re
from dataclasses import dataclass
from typing import Any

# 半开放沙箱：默认只读不删，以下模式判定为高危操作
_HIGH_RISK_CMD_PATTERNS = re.compile(
    r"\b(rm|rmdir|unlink|del|mkfs|dd|chmod|chown|kill|pkill|shutdown|reboot|git\s+reset|git\s+push\s+-f)\b",
    re.IGNORECASE,
)

HIGH_RISK_TOOLS = {
    "browser_requirements_capture": {"impact":"保存经审核选中的原子需求候选及证据，保留历史版本，不代表业务验收。","consequence_if_denied":"保留候选预览，不写入需求库。"},
    "browser_modules_capture": {
        "impact": "保存本次真实观察的共享业务模块目录，不归档或删除已有需求。",
        "consequence_if_denied": "仅保留模块候选预览。",
    },
    "source_preview_open": {
        "impact": "读取已授权源码并启动隔离的前端预览；明确允许构建时可能执行仓库构建脚本并下载依赖。",
        "consequence_if_denied": "不会拉取或运行目标源码。",
    },
    "browser_vision_probe": {
        "impact": "向配置的模型服务发起一次随机像素能力测试（不发送被测产品页面或业务数据，可能消耗模型额度）。",
        "consequence_if_denied": "不调用模型，视觉能力维持未验证。",
    },
    "browser_visual_next": {
        "impact": "将当前真实截图发送至配置的视觉模型；如授权安全执行，仅点击 Runner 对同一快照验证通过的导航控件。",
        "consequence_if_denied": "不发送截图，也不执行视觉建议。",
    },
    "browser_visual": {
        "impact": "将当前浏览器真实截图发送至平台配置的视觉模型服务，截图可能包含业务数据。",
        "consequence_if_denied": "仅保留浏览器结构化快照，不调用外部视觉模型。",
    },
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
    "trigger_pipeline_run": {
        "impact": "将触发平台一键全流程流水线（包含用例执行、安全扫描、性能/故障阶段），会消耗测试环境资源并产生新的执行记录。",
        "consequence_if_denied": "跳过自动触发流水线，仅基于现有报告与数据进行分析。",
    },
    "create_project_defect": {
        "impact": "将在项目中正式新建一条缺陷（Bug）工单记录，可能触发后续分诊或同步。",
        "consequence_if_denied": "不写入缺陷库，仅在最终总结中以文本形式列出问题。",
    },
    "write_local_file": {
        "impact": "将在本地磁盘创建或覆盖写入文件内容，可能修改项目代码或测试脚本。",
        "consequence_if_denied": "拒绝写入文件，保持本地文件不变。",
    },
    "edit_local_file": {
        "impact": "将对本地已有文件执行精准内容替换，可能修改项目代码或配置。",
        "consequence_if_denied": "拒绝修改文件，保持原文件不变。",
    },
    "stop_bg_task": {
        "impact": "将强制终止正在运行的后台进程（如开发服务器或长跑任务）。",
        "consequence_if_denied": "保持后台进程继续运行。",
    },
}


@dataclass
class AuthPolicy:
    mode: str = "step"  # "step" (关键节点确认) | "grant_all" (本次任务全权授权)
    granted_all: bool = False
    approved_steps: set[str] | None = None


def _build_file_diff_preview(tool_name: str, args: dict[str, Any]) -> str:
    """为高危文件写/改操作生成统一 Diff 预览，供用户授权前核对。"""
    try:
        p = pathlib.Path(str(args.get("path") or "")).expanduser().resolve()
        old_text = p.read_text(encoding="utf-8", errors="replace") if p.exists() and p.is_file() else ""
        if tool_name == "write_local_file":
            new_text = str(args.get("content") or "")
        elif tool_name == "edit_local_file":
            target = str(args.get("target") or "")
            repl = str(args.get("replacement") or "")
            new_text = old_text.replace(target, repl) if target else old_text
        else:
            return ""
        diff_lines = list(
            difflib.unified_diff(
                old_text.splitlines(),
                new_text.splitlines(),
                fromfile=f"a/{p.name}",
                tofile=f"b/{p.name}",
                lineterm="",
            )
        )
        return "\n".join(diff_lines[:80])[:2500]
    except Exception:
        return ""


def classify_tool_risk(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    """
    半开放沙箱风险判定：
    - 非高危：自动执行
    - 高危：返回具体操作、影响、Diff 预览与不授权后果，等待用户授权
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
        out: dict[str, Any] = {
            "high_risk": True,
            "operation": f"调用高危工具 `{tool_name}` (参数: {args.get('path') or args.get('title') or args.get('task_id') or args})",
            "impact": meta["impact"],
            "consequence_if_denied": meta["consequence_if_denied"],
        }
        if tool_name in ("write_local_file", "edit_local_file"):
            out["diff_preview"] = _build_file_diff_preview(tool_name, args)
        return out

    return {"high_risk": False}
