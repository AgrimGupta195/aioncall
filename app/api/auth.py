"""Authentication routes: signup, signin/login, and current user."""

from enum import Enum

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import (
    create_access_token,
    get_current_user,
    hash_password,
    verify_password,
)
from app.core.logging import get_logger
from app.db.models import User
from app.db.session import get_db

logger = get_logger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])


class UserRole(str, Enum):
    """Allowed user roles."""

    ENGINEER = "engineer"
    ADMIN = "admin"
    VIEWER = "viewer"


class SignupRequest(BaseModel):
    """Payload for creating a new user account."""

    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    role: UserRole = UserRole.ENGINEER


class SigninRequest(BaseModel):
    """Payload for signing in."""

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserPublic(BaseModel):
    """Public user representation (never includes password_hash)."""

    id: str
    email: EmailStr
    role: UserRole


class AuthResponse(BaseModel):
    """Response returned on successful signup or signin."""

    user: UserPublic
    access_token: str
    token_type: str = "bearer"


def _authenticate_user(db: Session, email: str, password: str) -> AuthResponse:
    """Validate credentials against the database and issue a JWT."""
    normalized_email = email.lower()
    user = db.scalar(select(User).where(User.email == normalized_email))
    if not user or not verify_password(password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    token = create_access_token(
        user_id=user.id,
        email=user.email,
        role=user.role,
    )
    logger.info("User signed in: %s", normalized_email)
    return AuthResponse(
        user=UserPublic(
            id=user.id,
            email=user.email,
            role=UserRole(user.role),
        ),
        access_token=token,
    )


@router.post(
    "/signup",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
)
def signup(payload: SignupRequest, db: Session = Depends(get_db)) -> AuthResponse:
    """Register a new user in PostgreSQL and return an access token."""
    normalized_email = payload.email.lower()
    existing = db.scalar(select(User).where(User.email == normalized_email))
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email is already registered",
        )

    user = User(
        email=normalized_email,
        password_hash=hash_password(payload.password),
        role=payload.role.value,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    token = create_access_token(
        user_id=user.id,
        email=user.email,
        role=user.role,
    )
    logger.info("New user signed up: %s (%s)", normalized_email, user.role)
    return AuthResponse(
        user=UserPublic(
            id=user.id,
            email=user.email,
            role=UserRole(user.role),
        ),
        access_token=token,
    )


@router.post("/signin", response_model=AuthResponse)
def signin(payload: SigninRequest, db: Session = Depends(get_db)) -> AuthResponse:
    """Authenticate an existing user and return a JWT."""
    return _authenticate_user(db, payload.email, payload.password)


@router.post("/login", response_model=AuthResponse)
def login(payload: SigninRequest, db: Session = Depends(get_db)) -> AuthResponse:
    """Alias for /auth/signin matching the project guide endpoint."""
    return _authenticate_user(db, payload.email, payload.password)


@router.get("/me", response_model=UserPublic)
def me(current_user: dict = Depends(get_current_user)) -> UserPublic:
    """Return the currently authenticated user's profile from the JWT."""
    return UserPublic(
        id=current_user["sub"],
        email=current_user["email"],
        role=UserRole(current_user["role"]),
    )
