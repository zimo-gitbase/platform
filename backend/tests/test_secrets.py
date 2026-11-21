from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.core.models import AuditLog
from apps.core.secrets import audit_token_use, get_secret_warnings, rotate_api_token

User = get_user_model()


class ValidateSecretsWeakKeyTest(TestCase):
    @override_settings(SECRET_KEY="django-insecure-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
    def test_validate_secrets_weak_key_insecure(self):
        warnings = get_secret_warnings()
        self.assertTrue(
            any("django-insecure" in w for w in warnings),
            f"Expected insecure-key warning, got: {warnings}",
        )

    @override_settings(SECRET_KEY="short")
    def test_validate_secrets_weak_key_too_short(self):
        warnings = get_secret_warnings()
        self.assertTrue(
            any("too short" in w for w in warnings),
            f"Expected short-key warning, got: {warnings}",
        )


class ValidateSecretsStrongKeyTest(TestCase):
    @override_settings(
        SECRET_KEY="a" * 60,
        PLATFORM_FERNET_KEY="some-fernet-key",
    )
    def test_validate_secrets_strong_key(self):
        warnings = get_secret_warnings()
        # Filter out only key-related warnings (there may be fernet warnings if key unset)
        key_warnings = [w for w in warnings if "SECRET_KEY" in w]
        self.assertEqual(key_warnings, [], f"Unexpected key warnings: {key_warnings}")


class RotateApiTokenTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="rotateuser", password="pass")

    def test_rotate_api_token(self):
        # Rotate token and check a new plain token is returned
        token = rotate_api_token(self.user)
        self.assertIsNotNone(token)
        self.assertGreater(len(token), 20)

        # AuditLog must have one "token_rotated" entry for this user
        log = AuditLog.objects.filter(actor=self.user, action="token_rotated").first()
        self.assertIsNotNone(log, "Expected AuditLog entry for token_rotated")
        self.assertEqual(log.detail["action"], "token_rotated")
        self.assertIn("new_prefix", log.detail)

    def test_rotate_api_token_twice_revokes_old(self):
        rotate_api_token(self.user)
        # Second rotation should succeed and there should be 2 audit entries
        rotate_api_token(self.user)
        count = AuditLog.objects.filter(actor=self.user, action="token_rotated").count()
        self.assertEqual(count, 2)
        # Only one ApiToken should exist after second rotation
        from apps.core.models import ApiToken
        self.assertEqual(ApiToken.objects.filter(user=self.user).count(), 1)


class AuditTokenUseTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="audituser", password="pass")

    def test_audit_token_use(self):
        endpoint = "/api/v1/projects/"
        audit_token_use(self.user, endpoint)

        log = AuditLog.objects.filter(actor=self.user, action="token_used").first()
        self.assertIsNotNone(log, "Expected AuditLog entry for token_used")
        self.assertEqual(log.detail["action"], "token_used")
        self.assertEqual(log.detail["endpoint"], endpoint)
