import uuid
from typing import Literal

from pydantic import BaseModel, EmailStr, Field


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class VerifyIn(BaseModel):
    token: str
    password: str = Field(min_length=10, max_length=200)


class UserCreate(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=200)
    department: str = Field(default="", max_length=200)
    system_role: Literal["admin", "manager", "user"] = "user"
    group_ids: list[uuid.UUID] = []


class UserUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    department: str | None = Field(default=None, max_length=200)
    system_role: Literal["admin", "manager", "user"] | None = None
    is_active: bool | None = None
    group_ids: list[uuid.UUID] | None = None


class GroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    group_id: uuid.UUID


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    archived: bool | None = None


class GrantIn(BaseModel):
    level: Literal["view", "upload", "project_manager"]


class AccessRequestIn(BaseModel):
    project_id: uuid.UUID
    level: Literal["view", "upload"] = "view"
    reason: str = Field(default="", max_length=500)


class FileUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=300)
    tags: list[str] | None = None
    folder_id: uuid.UUID | None = None  # sent as null to move the file to the top level


class FolderIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    parent_id: uuid.UUID | None = None


class FolderRename(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class SheetLink(BaseModel):
    sheet_url: str = Field(max_length=500)


class PublishIn(BaseModel):
    note: str = Field(default="", max_length=300)


class RecordSearch(BaseModel):
    q: str = Field("", max_length=200)
    filters: dict[str, dict] = Field(default_factory=dict, max_length=60)
    page: int = Field(1, ge=1, le=10_000)


class MappingIn(BaseModel):
    # column name -> variable name, or null for "not part of the model"
    columns: dict[str, str | None]


class RegisterIn(BaseModel):
    project_id: uuid.UUID | None = None  # empty = the company-wide register
    sheet_url: str = Field(max_length=500)


class ProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    job_title: str = Field(default="", max_length=200)
    phone: str = Field(default="", max_length=40, pattern=r"^[0-9+()\-.\s]*$")
    department: str | None = Field(default=None, max_length=200)  # administrators only


class PreferencesIn(BaseModel):
    theme: Literal["light", "dark", "system"]
    timezone: str = Field(max_length=64)
    date_format: Literal["dmy", "mdy", "ymd"]
    time_format: Literal["12h", "24h"]


class NotificationPrefsIn(BaseModel):
    access: bool
    files: bool


class PasswordIn(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(min_length=10, max_length=200)
