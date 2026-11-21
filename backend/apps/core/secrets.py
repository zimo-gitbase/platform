from __future__ import annotations

import hashlib
import secrets as _secrets
import logging
from typing import TYPE_CHECKING

from django.conf import settings

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser

logger = logging.getLogger(__name__)


def get_secret_warnings() -> list[str]:
    """Return a list of warning strings for insecure secret configuration."""
    warnings: list[str] = []

    secret_key: str = getattr(settings, "SECRET_KEY", "")
    if "django-insecure" in secret_key:
        warnings.append(
            "DJANGO_SECRET_KEY contains 'django-insecure' — replace with a strong random key."
        )
    elif len(secret_key) < 50:
        warnings.append(
            f"DJANGO_SECRET_KEY is too short ({len(secret_key)} chars); minimum 50 required."
        )

    import os
    fernet_key: str = getattr(settings, "PLATFORM_FERNET_KEY", "") or os.environ.get("PLATFORM_SECRET_KEY", "")
    if not fernet_key:
        warnings.append(
            "PLATFORM_SECRET_KEY / PLATFORM_FERNET_KEY is not set — encryption falls back to "
            "SECRET_KEY (works, but rotate with a dedicated key in production)."
        )

    return warnings


def validate_secrets() -> list[str]:
    """Validate secrets and return warnings (same as get_secret_warnings)."""
    return get_secret_warnings()


def rotate_api_token(user: AbstractBaseUser) -> str:
    """Generate a new API token for *user*, expire the old ones, and write an AuditLog entry.

    Returns the new plain-text token (shown only once).
    """
    from apps.core.models import ApiToken, AuditLog

    # Collect prefixes of existing tokens for audit trail
    old_tokens = list(user.api_tokens.all())
    old_prefixes = [_token_prefix(t.key_hash) for t in old_tokens]

    # Delete old tokens
    user.api_tokens.all().delete()

    # Generate new token
    plain_token = _secrets.token_urlsafe(32)
    key_hash = hashlib.sha256(plain_token.encode()).hexdigest()
    ApiToken.objects.create(user=user, key_hash=key_hash, name="rotated")

    new_prefix = plain_token[:8]

    AuditLog.objects.create(
        actor=user,
        action="token_rotated",
        object_type="ApiToken",
        object_id=str(user.pk),
        detail={
            "action": "token_rotated",
            "old_prefix": old_prefixes,
            "new_prefix": new_prefix,
        },
    )

    return plain_token


def audit_token_use(user: AbstractBaseUser, endpoint: str) -> None:
    """Write an AuditLog entry recording that *user* used an API token at *endpoint*."""
    from apps.core.models import AuditLog

    AuditLog.objects.create(
        actor=user,
        action="token_used",
        object_type="ApiToken",
        object_id=str(user.pk),
        detail={
            "action": "token_used",
            "endpoint": endpoint,
        },
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _token_prefix(key_hash: str) -> str:
    """Return a short, non-sensitive identifier derived from a token hash."""
    return key_hash[:8]
