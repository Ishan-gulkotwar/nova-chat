"""User management (admins only).

    GET   /api/users          all accounts
    PATCH /api/users/{id}     change role or (de)activate
"""

from collections.abc import Sequence

from fastapi import APIRouter, HTTPException, status
from sqlmodel import col, func, select

from app.auth import AdminUser
from app.db import SessionDep
from app.models import User, UserRole
from app.schemas import UserRead, UserUpdate

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=list[UserRead])
async def list_users(_admin: AdminUser, session: SessionDep) -> Sequence[User]:
    return (await session.exec(select(User).order_by(col(User.created_at)))).all()


@router.patch("/{user_id}", response_model=UserRead)
async def update_user(user_id: str, body: UserUpdate, admin: AdminUser, session: SessionDep) -> User:
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")

    demoting = body.role is not None and body.role != UserRole.ADMIN
    deactivating = body.is_active is False
    if user.id == admin.id and (demoting or deactivating):
        # Guard rail: an admin can't lock themselves (and possibly everyone) out.
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You can't remove your own admin access.")
    if user.role == UserRole.ADMIN and (demoting or deactivating):
        admins = (
            await session.exec(
                select(func.count()).select_from(User).where(User.role == UserRole.ADMIN, col(User.is_active))
            )
        ).one()
        if admins <= 1:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "There must be at least one active admin.")

    if body.role is not None:
        user.role = body.role
    if body.is_active is not None:
        user.is_active = body.is_active
    session.add(user)
    await session.commit()
    return user
