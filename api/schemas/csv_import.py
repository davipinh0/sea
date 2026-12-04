from decimal import Decimal
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _reject_formula_prefix(value):
    if value is None:
        return value
    as_str = str(value)
    if as_str and as_str[0] in _FORMULA_PREFIXES:
        raise ValueError(
            f"Cell cannot start with {as_str[0]!r} (formula injection prevention)"
        )
    return as_str


class _BaseImportRow(BaseModel):

    model_config = ConfigDict(extra="ignore")

    @model_validator(mode="before")
    @classmethod
    def _blank_cells_are_missing(cls, data):
        if isinstance(data, dict):
            return {k: (None if isinstance(v, str) and not v.strip() else v) for k, v in data.items()}
        return data


class ItemImportRow(_BaseImportRow):
    sku: str = Field(..., min_length=1, max_length=128)
    item_name: Optional[str] = Field(None, max_length=256)
    name: Optional[str] = Field(None, max_length=256)
    description: Optional[str] = Field(None, max_length=1000)
    category: Optional[str] = Field(None, max_length=128)
    weight_lbs: Optional[Decimal] = Field(None, ge=0, le=99999)
    weight: Optional[Decimal] = Field(None, ge=0, le=99999)
    default_bin: Optional[str] = Field(None, max_length=64)
    quantity: Optional[int] = Field(None, ge=0, le=1000000)
    qty: Optional[int] = Field(None, ge=0, le=1000000)
    size_class: Optional[Literal["PEQUENO", "GRANDE"]] = None
    compat_group: Optional[str] = Field(None, max_length=50)

    @field_validator(
        "sku", "item_name", "name", "description", "category", "default_bin",
        mode="before",
    )
    @classmethod
    def _no_formula(cls, v):
        return _reject_formula_prefix(v)

    def resolved_name(self) -> Optional[str]:
        return self.item_name or self.name

    def resolved_weight(self):
        return self.weight_lbs if self.weight_lbs is not None else self.weight

    def resolved_quantity(self) -> Optional[int]:
        return self.quantity if self.quantity is not None else self.qty


class BinImportRow(_BaseImportRow):
    bin_code: str = Field(..., min_length=1, max_length=64)
    bin_barcode: Optional[str] = Field(None, max_length=128)
    zone: Optional[str] = Field(None, max_length=64)
    zone_id: Optional[int] = Field(None, gt=0)
    warehouse_id: Optional[int] = Field(None, gt=0)
    bin_type: Optional[str] = Field(None, max_length=32)
    aisle: Optional[str] = Field(None, max_length=32)
    row_num: Optional[int] = Field(None, ge=0)
    level_num: Optional[int] = Field(None, ge=0)
    pick_sequence: Optional[int] = Field(None, ge=0)
    putaway_sequence: Optional[int] = Field(None, ge=0)
    description: Optional[str] = Field(None, max_length=200)
    capacity_units: Optional[int] = Field(None, gt=0, le=10000000)
    size_class: Optional[Literal["PEQUENO", "GRANDE"]] = None

    @field_validator(
        "bin_code", "bin_barcode", "zone", "bin_type", "aisle", "description",
        mode="before",
    )
    @classmethod
    def _no_formula(cls, v):
        return _reject_formula_prefix(v)


class PurchaseOrderImportRow(_BaseImportRow):
    po_number: str = Field(..., min_length=1, max_length=128)
    sku: str = Field(..., min_length=1, max_length=128)
    quantity: Optional[int] = Field(None, gt=0, le=1000000)
    quantity_expected: Optional[int] = Field(None, gt=0, le=1000000)
    warehouse_id: Optional[int] = Field(None, gt=0)
    vendor: Optional[str] = Field(None, max_length=200)
    expected_date: Optional[str] = Field(None, max_length=32)
    order_type: Optional[Literal["PM11", "PM12"]] = None

    @field_validator("po_number", "sku", "vendor", "expected_date", mode="before")
    @classmethod
    def _no_formula(cls, v):
        return _reject_formula_prefix(v)

    def resolved_quantity(self) -> Optional[int]:
        return self.quantity if self.quantity is not None else self.quantity_expected


class SalesOrderImportRow(_BaseImportRow):
    so_number: str = Field(..., min_length=1, max_length=128)
    sku: str = Field(..., min_length=1, max_length=128)
    quantity: Optional[int] = Field(None, gt=0, le=1000000)
    quantity_ordered: Optional[int] = Field(None, gt=0, le=1000000)
    warehouse_id: Optional[int] = Field(None, gt=0)
    customer: Optional[str] = Field(None, max_length=256)
    customer_phone: Optional[str] = Field(None, max_length=64)
    customer_address: Optional[str] = Field(None, max_length=512)
    billing_address_name:        Optional[str] = Field(None, max_length=200)
    billing_address_line1:       Optional[str] = Field(None, max_length=200)
    billing_address_line2:       Optional[str] = Field(None, max_length=200)
    billing_address_city:        Optional[str] = Field(None, max_length=100)
    billing_address_state:       Optional[str] = Field(None, max_length=100)
    billing_address_postal_code: Optional[str] = Field(None, max_length=32)
    billing_address_country:     Optional[str] = Field(None, max_length=64)
    billing_address_phone:       Optional[str] = Field(None, max_length=64)
    shipping_address_name:        Optional[str] = Field(None, max_length=200)
    shipping_address_line1:       Optional[str] = Field(None, max_length=200)
    shipping_address_line2:       Optional[str] = Field(None, max_length=200)
    shipping_address_city:        Optional[str] = Field(None, max_length=100)
    shipping_address_state:       Optional[str] = Field(None, max_length=100)
    shipping_address_postal_code: Optional[str] = Field(None, max_length=32)
    shipping_address_country:     Optional[str] = Field(None, max_length=64)
    shipping_address_phone:       Optional[str] = Field(None, max_length=64)

    @field_validator(
        "so_number", "sku", "customer", "customer_phone", "customer_address",
        "billing_address_name", "billing_address_line1", "billing_address_line2",
        "billing_address_city", "billing_address_state",
        "billing_address_postal_code", "billing_address_country",
        "billing_address_phone",
        "shipping_address_name", "shipping_address_line1", "shipping_address_line2",
        "shipping_address_city", "shipping_address_state",
        "shipping_address_postal_code", "shipping_address_country",
        "shipping_address_phone",
        mode="before",
    )
    @classmethod
    def _no_formula(cls, v):
        return _reject_formula_prefix(v)

    def resolved_quantity(self) -> Optional[int]:
        return self.quantity if self.quantity is not None else self.quantity_ordered


class TransferOrderImportRow(_BaseImportRow):

    sku: str = Field(..., min_length=1, max_length=128)
    quantity: int = Field(..., gt=0, le=1000000)

    @field_validator("sku", mode="before")
    @classmethod
    def _no_formula(cls, v):
        return _reject_formula_prefix(v)


class InventoryAdjustmentImportRow(_BaseImportRow):

    sku: str = Field(..., min_length=1, max_length=128)
    warehouse: str = Field(..., min_length=1, max_length=64)
    bin: str = Field(..., min_length=1, max_length=64)
    qty: int = Field(..., ge=-1000000, le=1000000)
    memo: Optional[str] = Field(None, max_length=500)

    @field_validator("sku", "warehouse", "bin", "memo", mode="before")
    @classmethod
    def _no_formula(cls, v):
        return _reject_formula_prefix(v)

    @field_validator("qty")
    @classmethod
    def _qty_nonzero(cls, v: int) -> int:
        if v == 0:
            raise ValueError("qty must be non-zero")
        return v
