import uuid

from app.services.auth import (
    create_session_token,
    hash_password,
    normalize_email,
    verify_password,
    verify_session_token,
)


def test_password_hash_verifies_matching_password_and_rejects_wrong_password() -> None:
    hashed = hash_password("correct-horse-battery")

    assert hashed != "correct-horse-battery"
    assert verify_password("correct-horse-battery", hashed) is True
    assert verify_password("wrong-password", hashed) is False
    assert verify_password("", hashed) is False


def test_normalize_email_strips_whitespace_and_lowercases() -> None:
    assert normalize_email("  Clara.Whitfield@Fabrikam.Example \n") == (
        "clara.whitfield@fabrikam.example"
    )


def test_session_token_round_trips_user_id() -> None:
    user_id = uuid.uuid4()
    token = create_session_token(user_id, secret="test-secret")

    assert verify_session_token(token, secret="test-secret") == user_id


def test_session_token_rejects_wrong_secret_tampering_and_expiry() -> None:
    user_id = uuid.uuid4()
    token = create_session_token(user_id, secret="test-secret")

    assert verify_session_token(token, secret="other-secret") is None
    assert verify_session_token(f"{token}tampered", secret="test-secret") is None
    assert verify_session_token(token, secret="test-secret", max_age_seconds=-1) is None
