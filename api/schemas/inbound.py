from typing import Any, Dict, Optional

from pydantic import BaseModel, ConfigDict, Field


class InboundBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_id: str = Field(min_length=1, max_length=128)
    external_version: str = Field(min_length=1, max_length=64)
    source_payload: Dict[str, Any]
    mapping_overrides: Optional[Dict[str, Any]] = None
