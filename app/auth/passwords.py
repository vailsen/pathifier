from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_hasher = PasswordHasher()

# verified against when the username does not exist, so both paths cost the same
_DUMMY_HASH = _hasher.hash("pathifier-timing-dummy")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(pw_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(pw_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(pw_hash: str) -> bool:
    return _hasher.check_needs_rehash(pw_hash)


def burn_verification(password: str) -> None:
    verify_password(_DUMMY_HASH, password)
