from typing import List, Optional, Union
from uuid import UUID

import json

from pydantic import BaseModel, ConfigDict


class SubscriptionFilter(BaseModel):

    model_config = ConfigDict(extra="forbid")

    event_types: Optional[List[str]] = None
    warehouse_ids: Optional[List[int]] = None
    aggregate_external_id_allowlist: Optional[List[UUID]] = None


def parse(value: Union[None, str, dict, "SubscriptionFilter"]) -> SubscriptionFilter:
    if isinstance(value, SubscriptionFilter):
        return value
    if value is None or value == "":
        return SubscriptionFilter()
    if isinstance(value, str):
        value = json.loads(value)
    return SubscriptionFilter.model_validate(value)
