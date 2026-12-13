import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models import User, UserRole
from app.schemas import AuthResponse, LoginRequest, RegisterRequest, UserOut
from app.security import (
    create_access_token,
    get_current_user,
    hash_password,
    normalize_email,
    verify_password,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _user_to_out(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        created_at=user.created_at,
    )


@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
async def register(
    payload: RegisterRequest,
    session: AsyncSession = Depends(get_db),
) -> AuthResponse:
    email = normalize_email(str(payload.email))
    pw_hash = await hash_password(payload.password)

    user = User(
        email=email,
        password_hash=pw_hash,
        full_name=payload.full_name.strip(),
        role=UserRole.CUSTOMER,
    )
    try:
        async with session.begin():
            existing = (
                await session.execute(select(User.id).where(User.email == email))
            ).scalar_one_or_none()
            if existing is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Email is already registered",
                )
            session.add(user)
            await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email is already registered",
        ) from exc

    token = create_access_token(user_id=user.id, email=user.email, role=user.role)
    logger.info("User registered", extra={"user_id": str(user.id), "role": user.role})
    return AuthResponse(user=_user_to_out(user), access_token=token)


@router.post("/login", response_model=AuthResponse)
async def login(
    payload: LoginRequest,
    session: AsyncSession = Depends(get_db),
) -> AuthResponse:
    email = normalize_email(str(payload.email))
    user = (
        await session.execute(select(User).where(User.email == email))
    ).scalar_one_or_none()

    if user is None or not await verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    token = create_access_token(user_id=user.id, email=user.email, role=user.role)
    logger.info("User logged in", extra={"user_id": str(user.id)})
    return AuthResponse(user=_user_to_out(user), access_token=token)


@router.get("/me", response_model=UserOut)
async def me(current_user: User = Depends(get_current_user)) -> UserOut:
    return _user_to_out(current_user)
