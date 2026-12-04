from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, UUID4


_TRACKING_MAX = 100
_CARRIER_MAX = 50
_SHIP_METHOD_MAX = 50
_USERNAME_MAX = 100
_VOID_REASON_MAX = 500


class Dimensions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    l: float = Field(..., gt=0, description="length in inches")
    w: float = Field(..., gt=0, description="width in inches")
    h: float = Field(..., gt=0, description="height in inches")


class ShipBody(BaseModel):

    model_config = ConfigDict(extra="forbid")

    tracking: str = Field(..., min_length=1, max_length=_TRACKING_MAX)
    carrier: str = Field(..., min_length=1, max_length=_CARRIER_MAX)
    ship_method: Optional[str] = Field(None, min_length=1, max_length=_SHIP_METHOD_MAX)
    operator_username: str = Field(..., min_length=1, max_length=_USERNAME_MAX)
    shipping_cost: Optional[Decimal] = Field(
        None, ge=0, max_digits=12, decimal_places=2
    )
    weight: Optional[float] = Field(None, gt=0)
    dims: Optional[Dimensions] = None
    manual_link: bool = False
    idempotency_key: UUID4


class VoidShipBody(BaseModel):

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(..., min_length=1, max_length=_VOID_REASON_MAX)
    operator_username: str = Field(..., min_length=1, max_length=_USERNAME_MAX)
    idempotency_key: UUID4
