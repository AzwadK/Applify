import base64
import hashlib
import hmac
import secrets

from cryptography.fernet import Fernet, InvalidToken
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${base64.b64encode(salt).decode('ascii')}${base64.b64encode(dk).decode('ascii')}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_b64, dk_b64 = stored.split("$", 2)
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64.encode("ascii"))
        expected = base64.b64decode(dk_b64.encode("ascii"))
    except (ValueError, TypeError):
        return False
    actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return hmac.compare_digest(actual, expected)


def _fernet_from_secret(secret_key: str) -> Fernet:
    digest = hashlib.sha256(secret_key.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(plaintext: str, secret_key: str) -> str:
    if not plaintext:
        return ""
    return _fernet_from_secret(secret_key).encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_secret(ciphertext: str, secret_key: str) -> str:
    if not ciphertext:
        return ""
    try:
        return _fernet_from_secret(secret_key).decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except InvalidToken:
        return ""


def mask_secret(plaintext: str) -> str:
    if not plaintext:
        return ""
    if len(plaintext) <= 4:
        return "••••"
    return f"••••••{plaintext[-4:]}"


def create_session_token(secret_key: str) -> str:
    serializer = URLSafeTimedSerializer(secret_key, salt="applify-owner-session")
    return serializer.dumps({"owner": True})


def verify_session_token(token: str, secret_key: str, max_age: int = 604800) -> bool:
    if not token:
        return False
    serializer = URLSafeTimedSerializer(secret_key, salt="applify-owner-session")
    try:
        data = serializer.loads(token, max_age=max_age)
        return bool(isinstance(data, dict) and data.get("owner") is True)
    except (BadSignature, SignatureExpired):
        return False
