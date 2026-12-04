from typing import List, Optional

from pydantic import BaseModel, Field, field_validator


SUPPORTED_CHANNELS = ("teams",)

DEFAULT_EVENT_FILTER = ["backorder.opened", "backorder.fulfillable"]

_BACKORDER_EVENT_TYPES = (
    "backorder.opened",
    "backorder.fulfillable",
    "backorder.cancelled",
)

_DISPATCHER_ALERT_EVENT_TYPES = (
    "dispatcher.delivery_stalled",
    "dispatcher.dlq_growth",
    "dispatcher.subscription_lagging",
    "dispatcher.subscription_paused",
)

ALLOWED_EVENT_TYPES = _BACKORDER_EVENT_TYPES + _DISPATCHER_ALERT_EVENT_TYPES


class CreateNotificationWebhookRequest(BaseModel):
    warehouse_id: int = Field(..., gt=0)
    channel_kind: str = Field(..., min_length=1, max_length=20)
    url:          str = Field(..., min_length=1, max_length=2048)
    event_filter: Optional[List[str]] = Field(default=None)
    enabled:      bool = Field(default=True)
    secret:       Optional[str] = Field(default=None, max_length=128)

    @field_validator("channel_kind")
    @classmethod
    def _kind_must_be_supported(cls, v: str) -> str:
        if v not in SUPPORTED_CHANNELS:
            raise ValueError(
                f"channel_kind must be one of {SUPPORTED_CHANNELS}; got {v!r}"
            )
        return v

    @field_validator("event_filter")
    @classmethod
    def _filter_values_must_be_known(cls, v):
        if v is None:
            return v
        for entry in v:
            if entry not in ALLOWED_EVENT_TYPES:
                raise ValueError(
                    f"event_filter value {entry!r} is not one of {ALLOWED_EVENT_TYPES}"
                )
        return v


class UpdateNotificationWebhookRequest(BaseModel):
    enabled:      Optional[bool] = None
    event_filter: Optional[List[str]] = None
    secret:       Optional[str] = Field(default=None, max_length=128)

    @field_validator("event_filter")
    @classmethod
    def _filter_values_must_be_known(cls, v):
        if v is None:
            return v
        for entry in v:
            if entry not in ALLOWED_EVENT_TYPES:
                raise ValueError(
                    f"event_filter value {entry!r} is not one of {ALLOWED_EVENT_TYPES}"
                )
        return v


class RotateNotificationWebhookUrlRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048)
