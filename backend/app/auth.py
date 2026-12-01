"""Authentication: password hashing, login tokens, and the "who is calling?" dependencies.

Passwords are hashed with Argon2id (via pwdlib), the current recommendation for
password storage: deliberately slow and memory-hard, so stolen hashes are
expensive to brute-force. Each hash embeds its own random salt.

After logging in, the client gets a JWT access token: a signed, tamper-proof
statement "user <id> is logged in until <time>". Every request sends it in an
`Authorization: Bearer <token>` header. The server verifies the signature and
expiry, then loads the user, so a deactivated user is locked out immediately.
"""

from datetime import timedelta
from typing import Annotated, Any

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pwdlib import PasswordHash

from app.db import SessionDep
from app.models import User, UserRole, utcnow
from app.security import derive_key

JWT_ALGORITHM = "HS256"
TOKEN_TYPE = "access"

password_hasher = PasswordHash.recommended()  # Argon2id with sensible parameters

# A real hash of a random string. Verifying against it when an email doesn't
# exist makes "unknown email" take as long as "wrong password", so response
# times don't reveal which emails have accounts.
_DUMMY_HASH = password_hasher.hash("timing-equalizer-not-a-real-password")


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    if password_hash is None:
        password_hasher.verify(password, _DUMMY_HASH)
        return False
    return password_hasher.verify(password, password_hash)


class TokenService:
    """Creates and verifies login tokens. The signing key is derived from SECRET_KEY."""

    def __init__(self, secret: str, expire_minutes: int) -> None:
        self._key = derive_key(secret, b"nova-chat/jwt-signing/v1")
        self._expires = timedelta(minutes=expire_minutes)

    @property
    def expires_in_seconds(self) -> int:
        return int(self._expires.total_seconds())

    def create(self, user_id: str) -> str:
        now = utcnow()
        claims: dict[str, Any] = {"sub": user_id, "type": TOKEN_TYPE, "iat": now, "exp": now + self._expires}
        return jwt.encode(claims, self._key, algorithm=JWT_ALGORITHM)

    def user_id_from(self, token: str) -> str | None:
        """The user id in a valid token, or None if it's invalid, expired or tampered with."""
        try:
            # Pinning `algorithms` blocks the classic "alg: none" / algorithm-confusion attacks.
            claims = jwt.decode(
                token, self._key, algorithms=[JWT_ALGORITHM], options={"require": ["exp", "sub"]}
            )
        except jwt.PyJWTError:
            return None
        if claims.get("type") != TOKEN_TYPE:
            return None
        return str(claims["sub"])


def get_token_service(request: Request) -> TokenService:
    service: TokenService = request.app.state.token_service
    return service


# auto_error=False: we raise our own 401 with a consistent message.
bearer_scheme = HTTPBearer(auto_error=False, description="Paste the access_token from /api/auth/login")


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    session: SessionDep,
    tokens: Annotated[TokenService, Depends(get_token_service)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> User:
    if credentials is None:
        raise _unauthorized("Not logged in")
    user_id = tokens.user_id_from(credentials.credentials)
    if user_id is None:
        raise _unauthorized("Your session has expired. Please log in again.")
    user = await session.get(User, user_id)
    if user is None or not user.is_active:
        raise _unauthorized("Your session has expired. Please log in again.")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def require_admin(user: CurrentUser) -> User:
    if user.role != UserRole.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only admins can do this.")
    return user


AdminUser = Annotated[User, Depends(require_admin)]
