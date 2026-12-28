"""临时环境配方服务：校验 compose → 以项目命名空间 docker compose up/down。
Docker 不可用（未装/守护未运行）时明确回报 unavailable 与装法，绝不假装已启动。
compose 文件落在 platform/.envrecipes/<recipe-id>/ 下，命名空间 platform-recipe-<id>
保证多配方互不干扰；down 默认不带 -v（保留数据卷），显式要求才删卷。
"""
from __future__ import annotations
import subprocess
from pathlib import Path


def _recipe_dir(recipe) -> Path:
    base = Path(__file__).resolve().parents[2] / ".envrecipes" / str(recipe.id)
    base.mkdir(parents=True, exist_ok=True)
    return base


def _namespace(recipe) -> str:
    return f"platform-recipe-{recipe.id}"


def parse_services(compose_yaml: str) -> list[str]:
    try:
        import yaml
    except ImportError:
        raise ValueError("后端环境缺少 PyYAML，无法解析 compose：请 pip install pyyaml")
    try:
        doc = yaml.safe_load(compose_yaml)
    except (yaml.YAMLError, RecursionError, ValueError) as exc:
        mark = getattr(exc,"problem_mark",None)
        location = f"（第 {mark.line+1} 行，第 {mark.column+1} 列）" if mark else ""
        raise ValueError(f"compose YAML 解析失败{location}") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("services"), dict) or not doc["services"]:
        raise ValueError("compose 必须包含非空的 services 段")
    if any(not isinstance(k,str) or not k.strip() or not isinstance(v,dict)
           for k,v in doc["services"].items()):
        raise ValueError("compose services 必须以服务名为键，每个服务需要配置对象")
    return sorted(doc["services"].keys())


def _docker() -> tuple[str | None, str]:
    from apps.core.engines import find_engine
    exe = find_engine("DOCKER_BIN", "docker", "docker")
    if not exe:
        return None, "未找到 docker：安装 Docker Desktop（Mac）或 docker engine 后重试"
    probe = subprocess.run([exe, "compose", "version"], capture_output=True, text=True, timeout=20)
    if probe.returncode != 0:
        return None, "docker compose 子命令不可用（需要 Compose v2）"
    info = subprocess.run([exe, "info"], capture_output=True, text=True, timeout=20)
    if info.returncode != 0:
        return None, "Docker 守护进程未运行：先启动 Docker Desktop 再重试"
    return exe, ""


def recipe_up(recipe) -> object:
    exe, err = _docker()
    if not exe:
        recipe.status = "unavailable"
        recipe.last_note = err
        recipe.save()
        return recipe
    d = _recipe_dir(recipe)
    compose_file = d / "docker-compose.yml"
    compose_file.write_text(recipe.compose_yaml, encoding="utf-8")
    proc = subprocess.run([exe, "compose", "-p", _namespace(recipe), "-f", str(compose_file), "up", "-d"],
                          capture_output=True, text=True, timeout=900, cwd=str(d))
    if proc.returncode == 0:
        recipe.status = "running"
        recipe.last_note = f"已启动服务：{', '.join(recipe.services)}（命名空间 {_namespace(recipe)}）"
    else:
        recipe.status = "error"
        recipe.last_note = "docker compose up 失败：" + (proc.stderr or proc.stdout or "")[-800:]
    recipe.save()
    return recipe


def recipe_down(recipe, remove_volumes: bool = False) -> object:
    exe, err = _docker()
    if not exe:
        recipe.status = "unavailable"
        recipe.last_note = err
        recipe.save()
        return recipe
    d = _recipe_dir(recipe)
    compose_file = d / "docker-compose.yml"
    if not compose_file.exists():
        compose_file.write_text(recipe.compose_yaml, encoding="utf-8")
    args = [exe, "compose", "-p", _namespace(recipe), "-f", str(compose_file), "down"]
    if remove_volumes:
        args.append("-v")
    proc = subprocess.run(args, capture_output=True, text=True, timeout=600, cwd=str(d))
    if proc.returncode == 0:
        recipe.status = "idle"
        recipe.last_note = "已销毁环境" + ("（含数据卷）" if remove_volumes else "（保留数据卷）")
    else:
        recipe.status = "error"
        recipe.last_note = "docker compose down 失败：" + (proc.stderr or proc.stdout or "")[-800:]
    recipe.save()
    return recipe


def serialize(recipe) -> dict:
    return {
        "id": recipe.id, "name": recipe.name, "compose_yaml": recipe.compose_yaml,
        "services": recipe.services, "status": recipe.status, "last_note": recipe.last_note,
        "created_at": recipe.created_at.isoformat() if recipe.created_at else None,
    }
