from typing import Optional

from pydantic import BaseModel, Field


class CreateVendorRequest(BaseModel):
    vendor_name: str = Field(..., min_length=1, max_length=200)
    contact_name: Optional[str] = Field(None, max_length=200)
    email: Optional[str] = Field(None, max_length=255)
    phone: Optional[str] = Field(None, max_length=50)
    billing_address: Optional[str] = Field(None, max_length=2000)
    remit_to_address: Optional[str] = Field(None, max_length=2000)
    tax_id: Optional[str] = Field(None, max_length=64)
    payment_terms: Optional[str] = Field(None, max_length=64)
    is_active: Optional[bool] = Field(True)


class UpdateVendorRequest(BaseModel):
    vendor_name: Optional[str] = Field(None, min_length=1, max_length=200)
    contact_name: Optional[str] = Field(None, max_length=200)
    email: Optional[str] = Field(None, max_length=255)
    phone: Optional[str] = Field(None, max_length=50)
    billing_address: Optional[str] = Field(None, max_length=2000)
    remit_to_address: Optional[str] = Field(None, max_length=2000)
    tax_id: Optional[str] = Field(None, max_length=64)
    payment_terms: Optional[str] = Field(None, max_length=64)
    is_active: Optional[bool] = Field(None)
