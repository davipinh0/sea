from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from middleware.auth_middleware import (
    V150_ENDPOINT_SLUGS,
    V170_INBOUND_RESOURCE_BY_ENDPOINT,
    V190_DOCKD_SLUG,
    V1100_POS_SLUG,
)


_INBOUND_RESOURCE_KEYS = frozenset(V170_INBOUND_RESOURCE_BY_ENDPOINT.values())

_KNOWN_ENDPOINT_SLUGS = (
    frozenset(V150_ENDPOINT_SLUGS.keys())
    | {V190_DOCKD_SLUG, V1100_POS_SLUG}
)


class CreateTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token_name: str = Field(..., min_length=1, max_length=128)
    warehouse_ids: List[int] = Field(default_factory=list)
    event_types: List[str] = Field(default_factory=list, max_length=64)
    endpoints: List[str] = Field(default_factory=list, max_length=64)
    connector_id: Optional[str] = Field(None, max_length=64)
    expires_at: Optional[datetime] = None
    source_system: Optional[str] = Field(None, max_length=64)
    inbound_resources: List[str] = Field(default_factory=list, max_length=16)
    mapping_override: bool = False
    mapping_overrides: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("endpoints")
    @classmethod
    def _known_slugs_only(cls, v: List[str]) -> List[str]:
        unknown = sorted({s for s in v if s not in _KNOWN_ENDPOINT_SLUGS})
        if unknown:
            raise ValueError(
                f"unknown endpoint slugs: {unknown}. "
                f"valid: {sorted(_KNOWN_ENDPOINT_SLUGS)}"
            )
        return v

    @field_validator("inbound_resources")
    @classmethod
    def _known_inbound_resources_only(cls, v: List[str]) -> List[str]:
        unknown = sorted({s for s in v if s not in _INBOUND_RESOURCE_KEYS})
        if unknown:
            raise ValueError(
                f"unknown inbound_resources: {unknown}. "
                f"valid: {sorted(_INBOUND_RESOURCE_KEYS)}"
            )
        return v

    @model_validator(mode="after")
    def _at_least_one_direction(self) -> "CreateTokenRequest":
        outbound = bool(self.endpoints)
        inbound = bool(self.source_system) and bool(self.inbound_resources)
        if not outbound and not inbound:
            raise ValueError(
                "Token must have at least one direction set: either "
                "endpoints (outbound) or source_system + inbound_resources "
                "(inbound)."
            )
        if bool(self.source_system) ^ bool(self.inbound_resources):
            raise ValueError(
                "source_system and inbound_resources must be set together "
                "or both omitted."
            )
        if self.mapping_override and not self.inbound_resources:
            raise ValueError(
                "mapping_override capability only applies to inbound "
                "tokens; set inbound_resources or clear mapping_override."
            )
        if self.mapping_overrides and not self.mapping_override:
            raise ValueError(
                "mapping_overrides requires mapping_override=true; the "
                "inbound handler ignores the JSONB unless the capability "
                "flag is set."
            )
        for key in self.mapping_overrides:
            if not isinstance(key, str) or not key:
                raise ValueError(
                    f"mapping_overrides key {key!r} must be a non-empty string"
                )
            if not key.replace("_", "").isalnum():
                raise ValueError(
                    f"mapping_overrides key {key!r} must be alphanumeric "
                    "with underscores (canonical-field-name shape)"
                )
        return self


class UpdateTokenRequest(BaseModel):

    token_name: Optional[str] = Field(None, min_length=1, max_length=128)
    warehouse_ids: Optional[List[int]] = None
    event_types: Optional[List[str]] = Field(None, max_length=64)
    endpoints: Optional[List[str]] = Field(None, max_length=64)
    expires_at: Optional[datetime] = None

    @field_validator("endpoints")
    @classmethod
    def _known_slugs_only(cls, v):
        if v is None:
            return v
        if not v:
            raise ValueError("endpoints must be non-empty when provided")
        unknown = sorted({s for s in v if s not in _KNOWN_ENDPOINT_SLUGS})
        if unknown:
            raise ValueError(
                f"unknown endpoint slugs: {unknown}. "
                f"valid: {sorted(_KNOWN_ENDPOINT_SLUGS)}"
            )
        return v
