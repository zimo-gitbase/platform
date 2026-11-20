"""带透明加密的文本字段：读时解密、写时加密。"""
from django.db import models

from .crypto import decrypt, encrypt


class EncryptedTextField(models.TextField):
    def from_db_value(self, value, expression, connection):
        return decrypt(value) if value else value

    def get_prep_value(self, value):
        return encrypt(value) if value else value
