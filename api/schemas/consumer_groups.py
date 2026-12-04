from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field


class ConnectorCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connector_id: str = Field(..., min_length=1, max_length=64)
    display_name: str = Field(..., min_length=1, max_length=128)


class ConnectorUpdateRequest(BaseModel):

    model_config = ConfigDict(extra="forbid")

    display_name: str = Field(..., min_length=1, max_length=128)


class SubscriptionFilter(BaseModel):

    model_config = ConfigDict(extra="forbid")

    event_types: Optional[List[str]] = Field(None, max_length=64)
    warehouse_ids: Optional[List[int]] = Field(None, max_length=64)


class ConsumerGroupCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    consumer_group_id: str = Field(..., min_length=1, max_length=64)
    connector_id: str = Field(..., min_length=1, max_length=64)
    subscription: SubscriptionFilter = Field(default_factory=SubscriptionFilter)
    acknowledge_replay: bool = False


class ConsumerGroupUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subscription: Optional[SubscriptionFilter] = None
