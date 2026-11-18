"""TS 爬虫客户端（全栈迁移第二步）：把自动抓取交给 runner 的 /crawl 端点执行。

基地址优先 CRAWLER_TS_URL，未设时复用 EXECUTOR_TS_URL（执行与爬取同一个服务）；
令牌复用 EXECUTOR_TS_TOKEN。runner 不可用时编排层自动回退本地 Python 爬虫，
行为与产出契约（JSONL 事件协议、入库结构身份）保持完全一致。
"""
from __future__ import annotations
import os

import requests


def base_url() -> str:
    return (os.environ.get("CRAWLER_TS_URL")
            or os.environ.get("EXECUTOR_TS_URL") or "").rstrip("/")


def _headers() -> dict:
    token = os.environ.get("EXECUTOR_TS_TOKEN", "")
    return {"Authorization": f"Bearer {token}"} if token else {}


def available() -> bool:
    base = base_url()
    if not base:
        return False
    try:
        return requests.get(f"{base}/health", timeout=2).status_code == 200
    except requests.RequestException:
        return False


def start(config: dict) -> str:
    base = base_url()
    if not base:
        return ""
    try:
        resp = requests.post(f"{base}/crawl", json={"config": config},
                             headers=_headers(), timeout=10)
        resp.raise_for_status()
        return str(resp.json().get("crawl_id") or "")
    except (requests.RequestException, ValueError):
        return ""


def snapshot(crawl_id: str) -> dict | None:
    try:
        resp = requests.get(f"{base_url()}/crawl/{crawl_id}",
                            headers=_headers(), timeout=10)
        resp.raise_for_status()
        return resp.json()
    except (requests.RequestException, ValueError):
        return None


def cancel(crawl_id: str) -> None:
    try:
        requests.post(f"{base_url()}/crawl/{crawl_id}/cancel",
                      headers=_headers(), timeout=5)
    except requests.RequestException:
        pass
