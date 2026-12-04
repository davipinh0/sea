import json
import re
from datetime import date
from decimal import Decimal
from typing import Annotated, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


AREA_CODE_PATTERN = r"^[A-Z][A-Z0-9_]{1,19}$"

class _LabelModel(BaseModel):

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _blank_to_none(cls, data):
        if isinstance(data, dict):
            return {
                k: (None if isinstance(v, str) and not v.strip() else v)
                for k, v in data.items()
            }
        return data


class OtHeaderFields(_LabelModel):

    barcode: Optional[str] = Field(None, max_length=100)
    origin_company: Optional[str] = Field(None, max_length=200)
    label_date: Optional[date] = None
    reservation_number: Optional[str] = Field(None, max_length=40)
    needed_date: Optional[date] = None
    department: Optional[str] = Field(None, max_length=60)
    pickup_location: Optional[str] = Field(None, max_length=120)
    unload_location: Optional[str] = Field(None, max_length=120)
    requester_name: Optional[str] = Field(None, max_length=120)
    service_order_type: Optional[Literal["PM11", "PM12"]] = None
    service_order_number: Optional[str] = Field(None, max_length=40)


class OtHeader(OtHeaderFields):
    ot_code: str = Field(..., min_length=1, max_length=50)
    receiver_name: Optional[str] = Field(None, max_length=120)


class OtMaterial(_LabelModel):
    material_code: str = Field(..., min_length=1, max_length=50)
    description: Optional[str] = Field(None, max_length=200)
    quantity: int = Field(..., gt=0, le=1000000)
    uom: Optional[str] = Field(None, max_length=10)
    lot_number: Optional[str] = Field(None, max_length=50)
    expiry_date: Optional[date] = None
    pack_weight_kg: Optional[int] = Field(None, gt=0, le=100000)

    @field_validator("uom")
    @classmethod
    def _unit_in_capitals(cls, v):
        return v.upper() if isinstance(v, str) else v

    service_order_type: Optional[Literal["PM11", "PM12"]] = None
    service_order_number: Optional[str] = Field(None, max_length=40)


class RegisterOtRequest(BaseModel):
    warehouse_id: int = Field(..., gt=0)
    header: OtHeader
    materials: List[OtMaterial] = Field(..., min_length=1, max_length=50)
    source: Literal["MANUAL", "ETIQUETA"] = "ETIQUETA"
    unrecognized: List[Annotated[str, Field(max_length=300)]] = Field(
        default_factory=list, max_length=50
    )


class RegisterFromBaseRequest(BaseModel):

    model_config = ConfigDict(str_strip_whitespace=True)

    warehouse_id: int = Field(..., gt=0)
    ot_code: str = Field(..., min_length=1, max_length=50)


class InterpretLabelRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=8000)


class UpdateOtDataRequest(OtHeaderFields):
    pass


class UpdateOtMaterialRequest(_LabelModel):
    quantity: Optional[int] = Field(None, gt=0, le=1000000)
    uom: Optional[str] = Field(None, max_length=10)
    lot_number: Optional[str] = Field(None, max_length=50)
    expiry_date: Optional[date] = None


class WithdrawalLine(BaseModel):
    inventory_id: int = Field(..., gt=0)
    quantity: int = Field(..., gt=0, le=1000000)


class CreateWithdrawalRequest(BaseModel):
    ot: str = Field(..., min_length=1, max_length=128)
    lines: List[WithdrawalLine] = Field(..., min_length=1, max_length=200)
    note: Optional[str] = Field(None, max_length=500)
    requester_email: Optional[str] = Field(None, max_length=254)

    @field_validator("requester_email")
    @classmethod
    def _email(cls, value):
        if value is None:
            return None
        value = value.strip().lower()
        if not value:
            return None
        local, at, domain = value.partition("@")
        if not at or not local or "." not in domain or " " in value or "@" in domain:
            raise ValueError("Informe um e-mail corporativo válido (ex.: nome@empresa.com).")
        return value


class CatalogMaterialFields(_LabelModel):
    description: str = Field(..., min_length=1, max_length=200)
    uom: Optional[str] = Field(None, max_length=10)
    pack_weight_kg: Optional[int] = Field(None, gt=0, le=100000)
    destino: Optional[str] = Field(None, pattern=AREA_CODE_PATTERN)
    tipo_material: Optional[str] = Field(None, pattern=AREA_CODE_PATTERN)
    criticidade: Optional[str] = Field(None, max_length=20)
    status_material: Optional[str] = Field(None, max_length=10)
    estoque_minimo: Optional[int] = Field(None, ge=0, le=100000000)
    ponto_reposicao: Optional[int] = Field(None, ge=0, le=100000000)
    mrp: Optional[str] = Field(None, max_length=20)
    valor_unitario: Optional[Decimal] = Field(None, ge=0, le=Decimal("999999999999.99"),
                                              decimal_places=2)
    contrato: Optional[str] = Field(None, max_length=40)
    item_contrato: Optional[str] = Field(None, max_length=20)


class CreateCatalogMaterialRequest(CatalogMaterialFields):
    material_code: str = Field(..., min_length=1, max_length=50)


class UpdateCatalogMaterialRequest(CatalogMaterialFields):
    pass


class BaseOtMaterial(_LabelModel):
    order_number: Optional[str] = Field(None, max_length=40)
    order_type: Optional[Literal["PM11", "PM12"]] = None
    material_code: str = Field(..., min_length=1, max_length=50)
    quantity: int = Field(..., gt=0, le=1000000)
    uom: Optional[str] = Field(None, max_length=10)


class CreateBaseOtRequest(_LabelModel):

    ot_number: str = Field(..., min_length=1, max_length=50)
    reservation_number: Optional[str] = Field(None, max_length=40)
    requester_name: Optional[str] = Field(None, max_length=120)
    needed_date: Optional[date] = None
    department: Optional[str] = Field(None, max_length=60)
    pickup_location: Optional[str] = Field(None, max_length=120)
    unload_location: Optional[str] = Field(None, max_length=120)
    materials: List[BaseOtMaterial] = Field(..., min_length=1, max_length=50)


class FuncionarioRequest(_LabelModel):

    matricula: str = Field(..., min_length=1, max_length=20)
    nome: str = Field(..., min_length=1, max_length=120)
    coordenacao: Optional[str] = Field(None, max_length=120)
    centro_custo: Optional[str] = Field(None, max_length=40)


class SaidaItem(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    material_code: str = Field(..., min_length=1, max_length=50)
    quantity: int = Field(..., gt=0, le=100000)


class RegistrarSaidaRequest(_LabelModel):

    warehouse_id: int = Field(..., gt=0)
    matricula: str = Field(..., min_length=1, max_length=20)
    itens: List[SaidaItem] = Field(..., min_length=1, max_length=50)
    obs: Optional[str] = Field(None, max_length=500)


class AreaImportRequest(BaseModel):

    model_config = ConfigDict(extra="forbid")

    warehouse_id: Optional[int] = Field(None, gt=0)
    records: List[dict] = Field(..., min_length=1, max_length=2000)
    ajustar_saldo: bool = False


class RegisterPushTokenRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    token: str = Field(..., min_length=10, max_length=200)
    secure_lock: bool = False
    device_name: Optional[str] = Field(None, max_length=100)


class EmprestimoRequest(_LabelModel):

    warehouse_id: int = Field(..., gt=0)
    matricula: str = Field(..., min_length=1, max_length=20)
    itens: List[SaidaItem] = Field(..., min_length=1, max_length=50)
    prazo: date
    obs: Optional[str] = Field(None, max_length=500)


class DevolucaoRequest(_LabelModel):
    warehouse_id: int = Field(..., gt=0)
    obs: Optional[str] = Field(None, max_length=500)


class PreferenciasRequest(BaseModel):

    model_config = ConfigDict(extra="forbid")

    prefs: dict = Field(..., max_length=50)

    @field_validator("prefs")
    @classmethod
    def _small_and_simple(cls, value):
        for key in value:
            if not isinstance(key, str) or not 1 <= len(key) <= 60:
                raise ValueError("Cada preferência precisa de um nome de até 60 caracteres.")
        if len(json.dumps(value, ensure_ascii=False)) > 16000:
            raise ValueError("Preferências grandes demais.")
        return value


class MaterialPhotoRequest(BaseModel):

    model_config = ConfigDict(extra="forbid")

    image: str = Field(..., min_length=1, max_length=1_500_000)


class NotificacoesVistasRequest(BaseModel):

    model_config = ConfigDict(extra="forbid")

    last_id: Optional[int] = Field(None, ge=0)


class LoginDecisionRequest(BaseModel):

    model_config = ConfigDict(str_strip_whitespace=True)

    approve: bool
    device_token: str = Field(..., min_length=10, max_length=200)


class TransferStockRequest(BaseModel):

    model_config = ConfigDict(str_strip_whitespace=True)

    inventory_id: int = Field(..., gt=0)
    to_bin_id: int = Field(..., gt=0)
    quantity: int = Field(..., gt=0, le=1000000)
    reason: Optional[str] = Field(None, max_length=500)


class EvaluateWithdrawalRequest(BaseModel):

    model_config = ConfigDict(str_strip_whitespace=True)

    approve: bool
    note: Optional[str] = Field(None, max_length=500)


class CancelWithdrawalRequest(BaseModel):

    model_config = ConfigDict(str_strip_whitespace=True)

    reason: str = Field(..., min_length=1, max_length=500)


SessionId = Annotated[str, Field(pattern=r"^[0-9a-f]{16}$")]


class EndSessionsRequest(BaseModel):

    ids: List[SessionId] = Field(..., min_length=1, max_length=50)


class NovoTipoMaterialRequest(BaseModel):

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    nome: str = Field(..., min_length=2, max_length=40)


class NovaAreaRequest(BaseModel):

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    codigo: str = Field(..., min_length=2, max_length=10)
    nome: str = Field(..., min_length=2, max_length=60)
    tipos: List[str] = Field(..., min_length=1, max_length=10)
    endereco: Optional[str] = Field(None, max_length=200)

    @field_validator("codigo")
    @classmethod
    def _codigo(cls, value: str) -> str:
        value = value.upper()
        if not re.fullmatch(r"[A-Z][A-Z0-9]{1,9}", value):
            raise ValueError("use de 2 a 10 letras e números, começando por letra")
        return value

    @field_validator("tipos")
    @classmethod
    def _tipos(cls, value: list[str]) -> list[str]:
        clean = [v.strip().upper() for v in value]
        if len(set(clean)) != len(clean):
            raise ValueError("tipo repetido")
        return clean


class ExportacaoRequest(BaseModel):

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    relatorio: str = Field(..., min_length=1, max_length=40)
    warehouse_id: Optional[int] = Field(None, gt=0)
    de: Optional[date] = None
    ate: Optional[date] = None

    @model_validator(mode="after")
    def _periodo(self):
        if self.de and self.ate and self.de > self.ate:
            raise ValueError("a data inicial é depois da final")
        return self
