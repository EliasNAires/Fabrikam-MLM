import uuid

import bcrypt
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

SESSION_COOKIE_NAME = "fabrikam_session"
SESSION_SALT = "fabrikam-session-v1"
SESSION_MAX_AGE_SECONDS = 60 * 60 * 24 * 7  # 7 days


def normalize_email(email: str) -> str:
    return email.strip().lower()


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    if not password or not password_hash:
        return False
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def create_session_token(user_id: uuid.UUID, secret: str) -> str:
    serializer = URLSafeTimedSerializer(secret_key=secret, salt=SESSION_SALT)
    return serializer.dumps(str(user_id))


def verify_session_token(
    token: str,
    secret: str,
    max_age_seconds: int = SESSION_MAX_AGE_SECONDS,
) -> uuid.UUID | None:
    if max_age_seconds < 0:
        return None
    serializer = URLSafeTimedSerializer(secret_key=secret, salt=SESSION_SALT)
    try:
        raw_id = serializer.loads(token, max_age=max_age_seconds)
        return uuid.UUID(str(raw_id))
    except (BadSignature, SignatureExpired, ValueError):
        return None
