from __future__ import annotations

import logging

from django.apps import AppConfig

logger = logging.getLogger(__name__)


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.core"

    def ready(self) -> None:
        from apps.core.secrets import validate_secrets
        from apps.core.tracing import setup_tracing

        for warning in validate_secrets():
            logger.warning(warning)
        setup_tracing()
