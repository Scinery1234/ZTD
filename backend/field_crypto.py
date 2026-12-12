"""
Encryption for private data at rest: coach chats, memory notes and calendar
tokens. The database only ever holds ciphertext, so a copy of the database or
a backup is useless without the key, which lives in a separate setting.

    DATA_ENCRYPTION_KEY   one secret, any long random string. To rotate, put
                          the new key first and keep the old one after a
                          comma ("new,old") until every row is re-encrypted.

Stored values look like "enc1:<Fernet token>". Values without that prefix are
rows written before encryption existed: they are read as they are, and the
startup migration encrypts them. Without a key nothing is encrypted (local
development and tests) and /api/health says so.

The key must be kept somewhere safe outside the server too: lose it and every
encrypted chat, note and calendar connection is unreadable for good.
"""
import base64
import hashlib
import logging
import os

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from sqlalchemy.types import Text, TypeDecorator

PREFIX = 'enc1:'
ENV = 'DATA_ENCRYPTION_KEY'

log = logging.getLogger(__name__)


class DecryptionError(RuntimeError):
    """A stored value could not be decrypted with any configured key."""


def _fernet_key(secret: str) -> bytes:
    # Any string works as a key: derive the 32 bytes Fernet needs from it.
    return base64.urlsafe_b64encode(hashlib.sha256(secret.encode('utf-8')).digest())


def _cipher():
    raw = os.getenv(ENV) or ''
    keys = [k.strip() for k in raw.split(',') if k.strip()]
    if not keys:
        return None
    return MultiFernet([Fernet(_fernet_key(k)) for k in keys])


def enabled() -> bool:
    return _cipher() is not None


def is_encrypted(value) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX)


def encrypt(value):
    """Plain text -> stored text. None stays None; already-encrypted values
    and (without a key) plain values pass through unchanged."""
    if value is None or is_encrypted(value):
        return value
    cipher = _cipher()
    if cipher is None:
        return value
    return PREFIX + cipher.encrypt(str(value).encode('utf-8')).decode('ascii')


def decrypt(value):
    """Stored text -> plain text. Plain (legacy) values pass through."""
    if not is_encrypted(value):
        return value
    cipher = _cipher()
    if cipher is None:
        raise DecryptionError(f'{ENV} is not set, so encrypted data cannot be read.')
    try:
        return cipher.decrypt(value[len(PREFIX):].encode('ascii')).decode('utf-8')
    except InvalidToken:
        raise DecryptionError(f'Stored data does not match any key in {ENV}.') from None


def needs_rotation(value) -> bool:
    """Encrypted, but not with the first (current) key."""
    if not is_encrypted(value):
        return False
    raw = [k.strip() for k in (os.getenv(ENV) or '').split(',') if k.strip()]
    if len(raw) < 2:
        return False
    try:
        Fernet(_fernet_key(raw[0])).decrypt(value[len(PREFIX):].encode('ascii'))
        return False
    except InvalidToken:
        return True


class EncryptedText(TypeDecorator):
    """A Text column whose contents are encrypted in the database."""
    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return encrypt(value)

    def process_result_value(self, value, dialect):
        return decrypt(value)


def diagnostics() -> dict:
    """For /api/health: whether encryption is on. Never key material."""
    raw = [k for k in (os.getenv(ENV) or '').split(',') if k.strip()]
    return {'key_set': bool(raw), 'keys': len(raw)}
