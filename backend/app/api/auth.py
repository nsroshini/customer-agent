from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserOut
from app.security.deps import AuthContext, CurrentUser, DbSession, get_auth_context
from app.security.ratelimit import per_ip
from app.services import auth_service

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post(
    "/register",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=per_ip("register"),
)
def register(body: RegisterRequest, db: DbSession) -> UserOut:
    try:
        user = auth_service.register_customer(db, body.email, body.password, body.full_name)
    except auth_service.EmailAlreadyRegisteredError:
        # Trade-off: this reveals that the email exists. Acceptable for a demo store; a real
        # deployment would send a verification email and always return the same response.
        raise HTTPException(status.HTTP_409_CONFLICT, "Email is already registered") from None
    return UserOut.model_validate(user)


@router.post("/login", response_model=TokenResponse, dependencies=per_ip("login"))
def login(body: LoginRequest, db: DbSession, request: Request) -> TokenResponse:
    # Behind a reverse proxy this is the real client only if uvicorn trusts that proxy
    # (FORWARDED_ALLOW_IPS); see SECURITY.md "Reverse proxy".
    client_ip = request.client.host if request.client else "unknown"
    try:
        token, expires_at = auth_service.authenticate(db, body.email, body.password, client_ip)
    except auth_service.AuthenticationError:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None
    return TokenResponse(access_token=token, expires_at=expires_at)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(ctx: Annotated[AuthContext, Depends(get_auth_context)], db: DbSession) -> None:
    auth_service.logout(db, ctx.user, ctx.claims)


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)
