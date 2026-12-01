"""Sign up, log in, and "who am I?".

    POST /api/auth/register   create an account (the first one becomes admin)
    POST /api/auth/login      exchange email + password for an access token
    GET  /api/auth/me         the logged-in user
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import func, select

from app.auth import CurrentUser, TokenService, get_token_service, hash_password, verify_password
from app.config import Settings
from app.db import SessionDep
from app.models import User, UserRole
from app.schemas import LoginRequest, RegisterRequest, TokenResponse, UserRead

router = APIRouter(prefix="/auth", tags=["auth"])

TokensDep = Annotated[TokenService, Depends(get_token_service)]


def token_response(user: User, tokens: TokenService) -> TokenResponse:
    return TokenResponse(
        access_token=tokens.create(user.id),
        expires_in=tokens.expires_in_seconds,
        user=UserRead.model_validate(user),
    )


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def register(
    body: RegisterRequest,
    session: SessionDep,
    request: Request,
    tokens: TokensDep,
) -> TokenResponse:
    settings: Settings = request.app.state.settings
    user_count = (await session.exec(select(func.count()).select_from(User))).one()
    is_first_user = user_count == 0
    if not is_first_user and not settings.allow_registration:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Sign-up is closed on this server.")

    user = User(
        email=body.email.lower(),
        name=body.name.strip(),
        password_hash=hash_password(body.password),
        # The first account administers the server (adds providers, manages users).
        role=UserRole.ADMIN if is_first_user else UserRole.USER,
    )
    session.add(user)
    try:
        await session.commit()
    except IntegrityError:  # the unique index on email caught a duplicate
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists.") from None
    return token_response(user, tokens)


@router.post("/login", response_model=TokenResponse)
async def login(
    body: LoginRequest,
    session: SessionDep,
    tokens: TokensDep,
) -> TokenResponse:
    user = (await session.exec(select(User).where(User.email == body.email.lower()))).first()
    # Same message whether the email or the password is wrong: don't reveal which emails exist.
    if not verify_password(body.password, user.password_hash if user else None) or user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect email or password.")
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This account has been deactivated.")
    return token_response(user, tokens)


@router.get("/me", response_model=UserRead)
async def me(user: CurrentUser) -> User:
    return user
