"""技术栈画像：从清单/依赖/容器/平台文件识别技术栈，供能力矩阵使用。

原则：只认证据（文件 + 依赖/镜像/配置片段），识别不到的就不写；devDependency 标注 scope=dev。
"""
from __future__ import annotations

import json
import os
import re

IGNORE_DIRS = {".git", "node_modules", "dist", "build", ".next", ".venv", "venv", "__pycache__",
               ".rivet", ".web-dist", "coverage", "test-results", "playwright-report", "vendor", "target"}

FRAMEWORK_HINTS = {
    "express": "Express", "koa": "Koa", "fastify": "Fastify", "@nestjs/core": "NestJS", "@hapi/hapi": "Hapi",
    "fastapi": "FastAPI", "flask": "Flask", "django": "Django", "djangorestframework": "DRF",
    "aiohttp": "aiohttp", "starlette": "Starlette",
    "spring-boot-starter-web": "Spring", "spring-boot": "Spring", "quarkus": "Quarkus", "micronaut": "Micronaut",
    "gin-gonic/gin": "Gin", "labstack/echo": "Echo", "go-chi/chi": "Chi", "gorilla/mux": "gorilla",
    "laravel/framework": "Laravel", "symfony/framework-bundle": "Symfony",
    "rails": "Rails", "sinatra": "Sinatra",
    "microsoft.aspnetcore": "ASP.NET", "actix-web": "Actix", "axum": "Axum",
    "electron": "Electron", "tauri": "Tauri", "react-native": "React Native", "flutter": "Flutter",
    "next": "Next.js", "nuxt": "Nuxt", "vue": "Vue", "react": "React", "svelte": "Svelte",
    "vite": "Vite", "webpack": "Webpack",
}

DB_HINTS = {
    "psycopg2": "postgresql", "psycopg2-binary": "postgresql", "asyncpg": "postgresql", "pg": "postgresql",
    "postgres": "postgresql", "mysqlclient": "mysql", "pymysql": "mysql", "mysql2": "mysql", "mysql": "mysql",
    "sqlite3": "sqlite", "better-sqlite3": "sqlite", "aiosqlite": "sqlite",
    "mongoose": "mongodb", "mongodb": "mongodb", "pymongo": "mongodb",
    "prisma": "prisma", "@prisma/client": "prisma", "sequelize": "sequelize", "typeorm": "typeorm",
    "sqlalchemy": "sqlalchemy", "gorm": "gorm", "django.db": "django_orm",
}

QUEUE_HINTS = {
    "kafkajs": "kafka", "kafka-node": "kafka", "confluent-kafka": "kafka", "kafka-python": "kafka",
    "amqplib": "rabbitmq", "pika": "rabbitmq", "aio-pika": "rabbitmq",
    "boto3": "sqs", "aws-sdk": "sqs", "@aws-sdk/client-sqs": "sqs",
    "celery": "celery", "bullmq": "bullmq", "bull": "bull", "sidekiq": "sidekiq",
    "redis": "redis", "ioredis": "redis",
}

SCHEDULER_HINTS = {
    "celery": "celery", "celery-beat": "celery", "node-cron": "node_cron", "node-schedule": "node_schedule",
    "apscheduler": "apscheduler", "quartz": "quartz", "sidekiq-cron": "sidekiq_cron",
    "bullmq": "bullmq_repeat", "@nestjs/schedule": "nestjs_schedule",
}

CACHE_HINTS = {"redis": "redis", "ioredis": "redis", "memcached": "memcached", "pymemcache": "memcached",
               "node-cache": "in_memory", "cachetools": "in_memory"}

PLATFORM_HINTS = {
    "electron": "desktop", "tauri": "desktop", "react-native": "mobile", "flutter": "mobile",
    "@capacitor/core": "mobile", "cordova": "mobile",
    "react": "web", "vue": "web", "svelte": "web", "next": "web", "nuxt": "web", "vite": "web",
}

COMPOSE_IMAGES = {
    "postgres": "postgresql", "mysql": "mysql", "mariadb": "mysql", "redis": "redis",
    "rabbitmq": "rabbitmq", "kafka": "kafka", "zookeeper": "zookeeper", "mongo": "mongodb",
    "minio": "s3", "elasticsearch": "elasticsearch",
}


def _read(path: str, limit: int = 512 * 1024) -> str:
    try:
        if os.path.getsize(path) > limit:
            return ""
        return open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        return ""


def _walk(root: str):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS and not d.startswith(".")]
        for name in filenames:
            yield dirpath, name


def _deps_from_package(text: str) -> list[tuple[str, str]]:
    try:
        data = json.loads(text)
    except Exception:
        return []
    out = []
    for key, scope in (("dependencies", "prod"), ("devDependencies", "dev"),
                       ("peerDependencies", "peer"), ("optionalDependencies", "optional")):
        for name in (data.get(key) or {}):
            out.append((str(name).lower(), scope))
    return out


def _deps_from_requirements(text: str) -> list[tuple[str, str]]:
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name = re.split(r"[<>=!~\[; ]", line, 1)[0].strip().lower()
        if name:
            out.append((name, "prod"))
    return out


def _deps_from_gomod(text: str) -> list[tuple[str, str]]:
    return [(m.group(1).lower(), "prod") for m in re.finditer(r"^\s*([\w.\-]+/[\w.\-/]+)\s+v", text, re.M)]


def _deps_from_pom(text: str) -> list[tuple[str, str]]:
    return [(m.group(1).lower(), "prod") for m in re.finditer(r"<artifactId>([^<]+)</artifactId>", text)]


def _deps_from_gradle(text: str) -> list[tuple[str, str]]:
    return [(m.group(1).lower(), "prod") for m in re.finditer(r"(?:implementation|api|compile)\s*['\"]([^:'\"]+:[^:'\"]+)", text)]


def _deps_from_gemfile(text: str) -> list[tuple[str, str]]:
    return [(m.group(1).lower(), "prod") for m in re.finditer(r"^\s*gem\s+['\"]([^'\"]+)", text, re.M)]


def _deps_from_composer(text: str) -> list[tuple[str, str]]:
    try:
        data = json.loads(text)
    except Exception:
        return []
    return [(str(k).lower(), "prod") for k in (data.get("require") or {})]


def _deps_from_csproj(text: str) -> list[tuple[str, str]]:
    return [(m.group(1).lower(), "prod") for m in re.finditer(r'PackageReference\s+Include="([^"]+)"', text)]


def _deps_from_cargo(text: str) -> list[tuple[str, str]]:
    out, section = [], ""
    for line in text.splitlines():
        if line.strip().startswith("["):
            section = line.strip()
            continue
        m = re.match(r"\s*([\w\-]+)\s*=", line)
        if m and "dependencies" in section:
            out.append((m.group(1).lower(), "prod"))
    return out


def build_stack(code_path: str, frameworks: dict | None = None) -> dict:
    """返回 {languages, frameworks, platforms, capabilities, evidence, files_scanned}。"""
    result = {"languages": {}, "frameworks": [], "platforms": [],
              "capabilities": {"database": [], "queue": [], "scheduler": [], "cache": []},
              "evidence": [], "files_scanned": 0}
    if not code_path or not os.path.isdir(code_path):
        return result

    def add(cap: str, tech: str, file: str, detail: str, scope: str = "prod"):
        tech = str(tech).lower()
        bucket = result["capabilities"][cap]
        for item in bucket:
            if item["tech"] == tech:
                if {"file": file, "detail": detail} not in item["evidence"]:
                    item["evidence"].append({"file": file, "detail": detail})
                return
        bucket.append({"tech": tech, "scope": scope,
                       "evidence": [{"file": file, "detail": detail}]})

    for dirpath, name in _walk(code_path):
        path = os.path.join(dirpath, name)
        rel = os.path.relpath(path, code_path)
        result["files_scanned"] += 1
        ext = os.path.splitext(name)[1].lower()
        result["languages"][ext or "(none)"] = result["languages"].get(ext or "(none)", 0) + 1
        deps: list[tuple[str, str]] = []
        if name == "package.json":
            deps = _deps_from_package(_read(path))
        elif name.startswith("requirements") and name.endswith(".txt"):
            deps = _deps_from_requirements(_read(path))
        elif name == "pyproject.toml":
            deps = [(m.group(1).lower(), "prod") for m in re.finditer(r"^\s*[\"']([A-Za-z0-9_.\-]+)[\"']?\s*[<>=]", _read(path), re.M)]
        elif name == "go.mod":
            deps = _deps_from_gomod(_read(path))
        elif name == "pom.xml":
            deps = _deps_from_pom(_read(path))
        elif name.startswith("build.gradle"):
            deps = _deps_from_gradle(_read(path))
        elif name == "Gemfile":
            deps = _deps_from_gemfile(_read(path))
        elif name == "composer.json":
            deps = _deps_from_composer(_read(path))
        elif name.endswith(".csproj"):
            deps = _deps_from_csproj(_read(path))
        elif name == "Cargo.toml":
            deps = _deps_from_cargo(_read(path))
        elif name.startswith("docker-compose") and name.endswith((".yml", ".yaml")):
            text = _read(path)
            for m in re.finditer(r"image:\s*[\"']?([\w./\-]+)", text):
                image = m.group(1).lower().split("/")[-1].split(":")[0]
                tech = COMPOSE_IMAGES.get(image)
                if tech:
                    add("database" if tech in ("postgresql", "mysql", "mongodb") else
                        "cache" if tech in ("redis",) else "queue" if tech in ("kafka", "rabbitmq") else "database",
                        tech, rel, f"image {image}")
        elif name.endswith((".yml", ".yaml")):
            text = _read(path)
            if re.search(r"kind:\s*CronJob", text):
                add("scheduler", "kubernetes_cronjob", rel, "kind: CronJob")
            for m in re.finditer(r"image:\s*([\w./\-:]+)", text):
                image = m.group(1).split("/")[-1].split(":")[0].lower()
                tech = COMPOSE_IMAGES.get(image)
                if tech:
                    add("database" if tech in ("postgresql", "mysql", "mongodb") else "queue",
                        tech, rel, f"image {image}")
        elif name == "AndroidManifest.xml":
            if "android" not in result["platforms"]:
                result["platforms"].append("android")
            result["evidence"].append({"file": rel, "detail": "AndroidManifest.xml"})
        elif name == "Podfile":
            if "ios" not in result["platforms"]:
                result["platforms"].append("ios")
            result["evidence"].append({"file": rel, "detail": "Podfile"})
        elif name == "index.html" and "web" not in result["platforms"]:
            result["platforms"].append("web")
            result["evidence"].append({"file": rel, "detail": "index.html"})
        elif name.endswith(".sql"):
            text = _read(path).lower()
            if any(tok in text for tok in ("timestamptz", "jsonb", " uuid", "serial", "bigserial")):
                add("database", "postgresql", rel, "SQL schema (PostgreSQL 特征)")
            elif "auto_increment" in text or "engine=innodb" in text:
                add("database", "mysql", rel, "SQL schema (MySQL 特征)")
            elif "autoincrement" in text:
                add("database", "sqlite", rel, "SQL schema (SQLite 特征)")
        elif name == "schema.prisma":
            m = re.search(r"provider\s*=\s*[\"'](postgresql|mysql|sqlite|mongodb)[\"']", _read(path))
            if m:
                add("database", m.group(1), rel, "datasource provider")

        for dep, scope in deps:
            for hints, cap in ((FRAMEWORK_HINTS, "framework"), (DB_HINTS, "database"),
                              (QUEUE_HINTS, "queue"), (SCHEDULER_HINTS, "scheduler"),
                              (CACHE_HINTS, "cache"), (PLATFORM_HINTS, "platform")):
                tech = hints.get(dep)
                if not tech:
                    continue
                if dep not in hints:
                    continue
                detail = f"{dep} ({scope})"
                if cap == "framework":
                    if tech not in result["frameworks"]:
                        result["frameworks"].append(tech)
                    result["evidence"].append({"file": rel, "detail": detail})
                elif cap == "platform":
                    if tech not in result["platforms"]:
                        result["platforms"].append(tech)
                    result["evidence"].append({"file": rel, "detail": detail})
                else:
                    add(cap, tech, rel, detail, scope)

    for tech in (frameworks or {}):
        if tech not in result["frameworks"]:
            result["frameworks"].append(tech)
    # 去重且保序
    result["platforms"] = list(dict.fromkeys(result["platforms"]))
    if "mobile" in result["platforms"] and any(p in result["platforms"] for p in ("android", "ios")):
        result["platforms"] = [p for p in result["platforms"] if p != "mobile"]
    result["frameworks"] = list(dict.fromkeys(result["frameworks"]))
    return result
