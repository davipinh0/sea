from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

VALID_ROLES = ("ADMIN", "USER")
EMAIL_PATTERN = r"^$|^[^@\s]+@[^@\s]+\.[^@\s]+$"


class UpdateUserPagePermissionsRequest(BaseModel):

    page_keys: List[str] = Field(default_factory=list, max_length=200)


class UserPhotoRequest(BaseModel):

    image: str = Field(..., min_length=1, max_length=1_500_000)


DEVICE_REMOVAL_REASONS = {
    "perdido": "Celular perdido",
    "roubado": "Celular roubado ou furtado",
    "troca": "Troca de celular",
    "defeito": "Celular com defeito",
    "desligamento": "Desligamento ou afastamento do funcionário",
    "funcao": "Mudança de função ou de setor",
    "suspeita": "Suspeita de uso indevido",
    "outro": "Outro",
}


class RemoveDevicesRequest(BaseModel):

    reasons: List[str] = Field(..., min_length=1, max_length=len(DEVICE_REMOVAL_REASONS))
    note: str = Field("", max_length=300)

    @field_validator("reasons")
    @classmethod
    def known_reasons(cls, value: List[str]) -> List[str]:
        unknown = [r for r in value if r not in DEVICE_REMOVAL_REASONS]
        if unknown:
            raise ValueError(f"Motivo desconhecido: {', '.join(unknown)}")
        return list(dict.fromkeys(value))

    @field_validator("note")
    @classmethod
    def strip_note(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def other_needs_note(self) -> "RemoveDevicesRequest":
        if "outro" in self.reasons and len(self.note) < 3:
            raise ValueError('Explique o motivo em "Outro".')
        return self


class CreateUserRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=150)
    password: Optional[str] = Field(None, min_length=1, max_length=256)
    auth_source: Literal["LOCAL", "AD"] = "LOCAL"
    full_name: str = Field(..., min_length=1, max_length=256)
    role: str = Field(..., min_length=1, max_length=32)
    warehouse_ids: List[int] = Field(default_factory=list)
    warehouse_id: Optional[int] = Field(None, gt=0)
    allowed_functions: List[str] = Field(default_factory=list)
    email: Optional[str] = Field(None, max_length=254, pattern=EMAIL_PATTERN)
    web_login_approval: bool = False

    @field_validator("role")
    @classmethod
    def validate_role(cls, v: str) -> str:
        if v not in VALID_ROLES:
            raise ValueError(f"role must be one of: {', '.join(VALID_ROLES)}")
        return v

    @model_validator(mode="after")
    def _password_for_local(self):
        if self.auth_source == "LOCAL" and not self.password:
            raise ValueError("Informe a senha inicial da conta local.")
        if self.auth_source == "AD" and self.password:
            raise ValueError("Conta AD não tem senha no SEA: a senha é a da empresa.")
        return self


class UpdateUserRequest(BaseModel):
    full_name: Optional[str] = Field(None, min_length=1, max_length=256)
    role: Optional[str] = Field(None, min_length=1, max_length=32)
    warehouse_id: Optional[int] = Field(None, gt=0)
    warehouse_ids: Optional[List[int]] = None
    allowed_functions: Optional[List[str]] = None
    is_active: Optional[bool] = None
    password: Optional[str] = Field(None, min_length=1, max_length=256)
    email: Optional[str] = Field(None, max_length=254, pattern=EMAIL_PATTERN)
    web_login_approval: Optional[bool] = None
    auth_source: Optional[Literal["LOCAL", "AD"]] = None

    @field_validator("role")
    @classmethod
    def validate_role(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in VALID_ROLES:
            raise ValueError(f"role must be one of: {', '.join(VALID_ROLES)}")
        return v
