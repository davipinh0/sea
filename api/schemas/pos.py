from datetime import datetime
from typing import List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, UUID4, model_validator
from typing_extensions import Annotated


_SKU_MAX = 50
_WAREHOUSE_CODE_MAX = 20
_BIN_CODE_MAX = 50

_QTY_MIN = 1
_QTY_MAX = 10000

_LINES_MIN = 1
_LINES_MAX = 200


class ValidateCartLine(BaseModel):

    model_config = ConfigDict(extra="forbid")

    sku:          str = Field(..., min_length=1, max_length=_SKU_MAX)
    warehouse_id: str = Field(..., min_length=1, max_length=_WAREHOUSE_CODE_MAX)
    bin_id:       str = Field(..., min_length=1, max_length=_BIN_CODE_MAX)
    quantity:     int = Field(..., ge=_QTY_MIN, le=_QTY_MAX)


class ValidateCartBody(BaseModel):

    model_config = ConfigDict(extra="forbid")

    lines: List[ValidateCartLine] = Field(
        ...,
        min_length=_LINES_MIN,
        max_length=_LINES_MAX,
    )


_EXTERNAL_TXN_REF_MAX = 128
_SO_NUMBER_MAX        = 128
_CASHIER_ID_MAX       = 100
_TERMINAL_ID_MAX      = 100
_FULFILLMENT_NOTE_MAX = 500
_MEMO_MAX             = 4096
_CARD_BRAND_MAX       = 50
_CARD_LAST4_LEN       = 4
_AUTH_CODE_MAX        = 50

_CENTS_MIN = 0
_CENTS_MAX = 10**12 - 1


class CheckoutLine(BaseModel):

    model_config = ConfigDict(extra="forbid")

    sku:               str           = Field(..., min_length=1, max_length=_SKU_MAX)
    warehouse_id:      str           = Field(..., max_length=_WAREHOUSE_CODE_MAX)
    bin_id:            str           = Field(..., max_length=_BIN_CODE_MAX)
    quantity:          int           = Field(..., ge=_QTY_MIN, le=_QTY_MAX)
    unit_price_cents:  int           = Field(..., ge=_CENTS_MIN, le=_CENTS_MAX)
    tax_cents:         int           = Field(..., ge=_CENTS_MIN, le=_CENTS_MAX)
    line_total_cents:  int           = Field(..., ge=_CENTS_MIN, le=_CENTS_MAX)
    fulfillment_note:  Optional[str] = Field(None, max_length=_FULFILLMENT_NOTE_MAX)


class CardTender(BaseModel):

    model_config = ConfigDict(extra="forbid")

    type:         Literal["card"] = "card"
    amount_cents: int             = Field(..., ge=_CENTS_MIN, le=_CENTS_MAX)
    card_brand:   str             = Field(..., min_length=1, max_length=_CARD_BRAND_MAX)
    card_last4:   str             = Field(..., min_length=_CARD_LAST4_LEN, max_length=_CARD_LAST4_LEN)
    auth_code:    str             = Field(..., min_length=1, max_length=_AUTH_CODE_MAX)
    external_ref: str             = Field(..., min_length=1, max_length=_EXTERNAL_TXN_REF_MAX)


class CashTender(BaseModel):

    model_config = ConfigDict(extra="forbid")

    type:                  Literal["cash"] = "cash"
    amount_cents:          int             = Field(..., ge=_CENTS_MIN, le=_CENTS_MAX)
    amount_tendered_cents: int             = Field(..., ge=_CENTS_MIN, le=_CENTS_MAX)
    change_cents:          int             = Field(..., ge=_CENTS_MIN, le=_CENTS_MAX)


Tender = Annotated[
    Union[CardTender, CashTender],
    Field(discriminator="type"),
]


class PaymentSummary(BaseModel):

    model_config = ConfigDict(extra="forbid")

    method:         Literal["card", "cash", "split"]
    subtotal_cents: int          = Field(..., ge=_CENTS_MIN, le=_CENTS_MAX)
    shipping_cents: int          = Field(0, ge=_CENTS_MIN, le=_CENTS_MAX)
    tax_cents:      int          = Field(..., ge=_CENTS_MIN, le=_CENTS_MAX)
    total_cents:    int          = Field(..., ge=_CENTS_MIN, le=_CENTS_MAX)
    tenders:        List[Tender] = Field(..., min_length=1, max_length=8)


class ShippingAddress(BaseModel):

    model_config = ConfigDict(extra="forbid")

    name:        Optional[str] = Field(None, max_length=200)
    line1:       Optional[str] = Field(None, max_length=200)
    line2:       Optional[str] = Field(None, max_length=200)
    city:        Optional[str] = Field(None, max_length=100)
    state:       Optional[str] = Field(None, max_length=100)
    postal_code: Optional[str] = Field(None, max_length=32)
    country:     Optional[str] = Field(None, max_length=64)
    phone:       Optional[str] = Field(None, max_length=64)


class ReturnedItem(BaseModel):

    model_config = ConfigDict(extra="forbid")

    sku:      str = Field(..., min_length=1, max_length=_SKU_MAX)
    quantity: int = Field(..., ge=_QTY_MIN, le=_QTY_MAX)


class CheckoutBody(BaseModel):

    model_config = ConfigDict(extra="forbid")

    idempotency_key:   UUID4
    external_txn_ref:  Optional[str]   = Field(None, max_length=_EXTERNAL_TXN_REF_MAX)
    cashier_id:        str             = Field(..., min_length=1, max_length=_CASHIER_ID_MAX)
    terminal_id:       str             = Field(..., min_length=1, max_length=_TERMINAL_ID_MAX)
    completed_at:      datetime
    payment_summary:   PaymentSummary
    lines:             List[CheckoutLine] = Field(..., min_length=_LINES_MIN, max_length=_LINES_MAX)
    is_phone_order:    bool            = False
    customer_name:     Optional[str]   = Field(None, max_length=200)
    customer_phone:    Optional[str]   = Field(None, max_length=50)
    customer_email:    Optional[str]   = Field(None, max_length=200)
    ship_address:      Optional[str]   = Field(None, max_length=500)
    order_origin:      Optional[str]   = Field(None, max_length=64)
    shipping_address:  Optional[ShippingAddress] = None
    ship_method:       Optional[str]   = Field(None, max_length=50)
    memo:              Optional[str]   = Field(None, max_length=_MEMO_MAX)
    order_type:        Optional[Literal["sale", "replacement", "exchange"]] = None
    parent_so_number:  Optional[str]   = Field(None, max_length=64)
    returned_items:    Optional[List[ReturnedItem]] = Field(None, max_length=_LINES_MAX)
    backorder:         bool            = False

    @model_validator(mode="after")
    def _require_location_unless_backorder(self) -> "CheckoutBody":
        if not self.backorder:
            for idx, line in enumerate(self.lines):
                if not line.warehouse_id or not line.bin_id:
                    raise ValueError(
                        f"line {idx}: warehouse_id and bin_id are required "
                        f"unless backorder is true"
                    )
        return self


_ORIGINAL_SO_RE = r"^POS-\d+$"


class RefundLine(BaseModel):

    model_config = ConfigDict(extra="forbid")

    sku:          str = Field(..., min_length=1, max_length=_SKU_MAX)
    warehouse_id: str = Field(..., min_length=1, max_length=_WAREHOUSE_CODE_MAX)
    bin_id:       str = Field(..., min_length=1, max_length=_BIN_CODE_MAX)
    quantity:     int = Field(..., ge=_QTY_MIN, le=_QTY_MAX)


class RefundBody(BaseModel):

    model_config = ConfigDict(extra="forbid")

    idempotency_key:           UUID4
    original_so_id:            str             = Field(..., pattern=_ORIGINAL_SO_RE, max_length=_SKU_MAX + 16)
    original_external_txn_ref: str             = Field(..., min_length=1, max_length=_EXTERNAL_TXN_REF_MAX)
    external_refund_ref:       str             = Field(..., min_length=1, max_length=_EXTERNAL_TXN_REF_MAX)
    cashier_id:                str             = Field(..., min_length=1, max_length=_CASHIER_ID_MAX)
    terminal_id:               str             = Field(..., min_length=1, max_length=_TERMINAL_ID_MAX)
    completed_at:              datetime
    refund_summary:            PaymentSummary
    lines:                     Optional[List[RefundLine]] = Field(None, min_length=1, max_length=_LINES_MAX)


class ReferenceOrderLine(BaseModel):

    model_config = ConfigDict(extra="forbid")

    sku:      str = Field(..., min_length=1, max_length=_SKU_MAX)
    quantity: int = Field(..., ge=_QTY_MIN, le=_QTY_MAX)


class ReferenceOrderBody(BaseModel):

    model_config = ConfigDict(extra="forbid")

    so_number:     str                       = Field(..., min_length=1, max_length=_SO_NUMBER_MAX)
    customer_name: Optional[str]             = Field(None, max_length=200)
    lines:         List[ReferenceOrderLine]  = Field(..., min_length=1, max_length=_LINES_MAX)
