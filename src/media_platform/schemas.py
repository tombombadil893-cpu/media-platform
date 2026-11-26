import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints

Username = Annotated[
    str,
    StringConstraints(to_lower=True, strip_whitespace=True, pattern=r"^[a-z0-9][a-z0-9_.-]{2,63}$"),
]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Language = Annotated[
    str, StringConstraints(pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$", max_length=16)
]
Password = Annotated[SecretStr, Field(min_length=12, max_length=256)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Output(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Login(Input):
    username: Username
    password: SecretStr = Field(min_length=1, max_length=256)


class UserCreate(Input):
    username: Username
    password: Password
    role: Literal["admin", "member"] = "member"


class ProfileMemberAdd(Input):
    username: Username


class UserView(Output):
    id: uuid.UUID
    username: str
    role: str
    active: bool
    created_at: datetime


class SessionView(Output):
    id: uuid.UUID
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None


class LoginResult(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime
    user: UserView


class PasswordChange(Input):
    current_password: SecretStr = Field(min_length=1, max_length=256)
    new_password: Password


class UserStatus(Input):
    active: bool


class ProfileCreate(Input):
    name: Name
    anime_audio_language: Language = "ru"
    audio_language: Language = "en"
    subtitle_language: Language | None = "en"


class ProfileUpdate(ProfileCreate):
    version: int = Field(ge=1)


class ProfileView(Output):
    id: uuid.UUID
    owner_id: uuid.UUID
    name: str
    anime_audio_language: str
    audio_language: str
    subtitle_language: str | None
    version: int
    created_at: datetime


class PingPayload(Input):
    delay_seconds: float = Field(default=0.0, ge=0, le=30, allow_inf_nan=False)


class JobCreate(Input):
    kind: Literal["maintenance.ping"] = "maintenance.ping"
    payload: PingPayload = Field(default_factory=PingPayload)
    priority: int = Field(default=0, ge=-100, le=100)
    max_attempts: int = Field(default=3, ge=1, le=10)


class JobView(Output):
    id: uuid.UUID
    kind: str
    state: str
    priority: int
    attempts: int
    max_attempts: int
    created_at: datetime
    run_after: datetime
    finished_at: datetime | None
    error_code: str | None
    result: dict | None
