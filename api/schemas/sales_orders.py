from typing import List, Optional

from pydantic import BaseModel, Field, model_validator


ADDRESS_FIELD_NAMES = (
    "billing_address_name", "billing_address_line1", "billing_address_line2",
    "billing_address_city", "billing_address_state",
    "billing_address_postal_code", "billing_address_country",
    "billing_address_phone",
    "shipping_address_name", "shipping_address_line1", "shipping_address_line2",
    "shipping_address_city", "shipping_address_state",
    "shipping_address_postal_code", "shipping_address_country",
    "shipping_address_phone",
)


class SOLineEntry(BaseModel):
    item_id: int = Field(..., gt=0)
    quantity_ordered: int = Field(..., gt=0, le=1000000)
    line_number: Optional[int] = Field(None, ge=1)


class AdminPickLineEntry(BaseModel):
    so_line_id: int = Field(..., gt=0)
    bin_id: int = Field(..., gt=0)
    quantity: int = Field(..., gt=0, le=1000000)


class AdminPickRequest(BaseModel):
    lines: List[AdminPickLineEntry] = Field(..., min_length=1)


class RmaLineEntry(BaseModel):
    item_id: int = Field(..., gt=0)
    quantity: int = Field(..., gt=0, le=1000000)
    original_so_line_id: Optional[int] = Field(None, gt=0)


class CreateRmaRequest(BaseModel):
    lines: List[RmaLineEntry] = Field(..., min_length=1)
    memo: Optional[str] = Field(None, max_length=4000)


class ReceiveRmaRequest(BaseModel):
    item_id: int = Field(..., gt=0)
    quantity: int = Field(..., gt=0, le=1000000)
    warehouse_id: int = Field(..., gt=0)
    bin_id: int = Field(..., gt=0)
    notes: Optional[str] = Field(None, max_length=500)
    idempotency_key: Optional[str] = Field(None, max_length=64)


class CreateSalesOrderRequest(BaseModel):
    so_number: str = Field(..., min_length=1, max_length=128)
    warehouse_id: int = Field(..., gt=0)
    lines: List[SOLineEntry] = Field(..., min_length=1)
    so_barcode: Optional[str] = Field(None, max_length=128)
    customer_name: Optional[str] = Field(None, max_length=256)
    customer_phone: Optional[str] = Field(None, max_length=64)
    customer_email: Optional[str] = Field(None, max_length=255)
    customer_address: Optional[str] = Field(None, max_length=512)
    ship_method: Optional[str] = Field(None, max_length=100)
    ship_address: Optional[str] = Field(None, max_length=512)
    ship_by_date: Optional[str] = Field(None, max_length=32)
    memo: Optional[str] = Field(None, max_length=4096)
    order_origin: Optional[str] = Field(None, max_length=64)


class UpdateSalesOrderRequest(BaseModel):
    so_number: Optional[str] = Field(None, min_length=1, max_length=128)
    so_barcode: Optional[str] = Field(None, max_length=128)
    customer_name: Optional[str] = Field(None, max_length=256)
    customer_phone: Optional[str] = Field(None, max_length=64)
    customer_email: Optional[str] = Field(None, max_length=255)
    customer_address: Optional[str] = Field(None, max_length=512)
    ship_method: Optional[str] = Field(None, max_length=100)
    ship_address: Optional[str] = Field(None, max_length=512)
    ship_by_date: Optional[str] = Field(None, max_length=32)
    priority: Optional[int] = Field(None, ge=0, le=10)
    memo: Optional[str] = Field(None, max_length=4096)
    status: Optional[str] = Field(None, max_length=32)
    carrier: Optional[str] = Field(None, max_length=64)
    tracking_number: Optional[str] = Field(None, max_length=128)
    shipped_at: Optional[str] = Field(None, max_length=64)
    source_system: Optional[str] = Field(None, max_length=64)
    order_origin: Optional[str] = Field(None, max_length=64)


class AddSalesOrderLineRequest(BaseModel):

    item_id: int = Field(..., gt=0)
    quantity_ordered: int = Field(..., gt=0, le=1000000)


class UpdateSalesOrderLineRequest(BaseModel):

    quantity_ordered: int = Field(..., gt=0, le=1000000)


class RevertSalesOrderStatusRequest(BaseModel):

    new_status: str = Field(..., min_length=1, max_length=32)
    release_pick_task_ids: List[int] = Field(default_factory=list)


class UpdateSalesOrderAddressRequest(BaseModel):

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

    @model_validator(mode="after")
    def _at_least_one_field_present(self) -> "UpdateSalesOrderAddressRequest":
        if not self.model_fields_set:
            raise ValueError(
                "address PATCH body must set at least one field; "
                "send an empty string to clear a field."
            )
        return self


class UpdateLineAllocationRequest(BaseModel):

    delta: int = Field(..., ge=-1000000, le=1000000)


class PartialFulfillLineEntry(BaseModel):

    so_line_id: int = Field(..., gt=0)
    short_qty:  int = Field(..., gt=0, le=1000000)


class PartialFulfillRequest(BaseModel):

    lines: List[PartialFulfillLineEntry] = Field(..., min_length=1, max_length=200)
    reason_detail: Optional[str] = Field(None, max_length=500)


class CancelBackorderRequest(BaseModel):

    cancellation_reason: Optional[str] = Field("other", max_length=50)


class MarkSalesOrdersPrintedRequest(BaseModel):

    so_ids: List[int] = Field(..., min_length=1, max_length=200)


class UpdateSalesOrderMemoRequest(BaseModel):

    memo: Optional[str] = Field(..., max_length=4000)
