"""Established authenticated encryption; independent keyed duplicate detection."""
import hashlib
import hmac
from cryptography.fernet import Fernet
from app.core.config import settings

def storage_keys():
    encryption = settings.DATA_ENCRYPTION_KEY.get_secret_value()
    fingerprint = settings.IDENTITY_FINGERPRINT_KEY.get_secret_value()
    if not encryption or len(fingerprint.encode()) < 32:
        raise ValueError('Identity storage is not configured')
    try:
        cipher = Fernet(encryption.encode())
    except (ValueError, TypeError):
        raise ValueError('Identity storage is not configured') from None
    return cipher, fingerprint.encode()

def identity_storage_available():
    try: storage_keys()
    except ValueError: return False
    return True

def protect_identity(kind: str, number: str):
    cipher, key = storage_keys()
    encrypted = cipher.encrypt(number.encode()).decode()
    fingerprint = hmac.new(key, (kind + ':' + number).encode(), hashlib.sha256).hexdigest()
    return encrypted, fingerprint
