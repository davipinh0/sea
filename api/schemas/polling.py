from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PollQuery(BaseModel):

    after: Optional[int] = Field(None, ge=0)
    consumer_group: Optional[str] = Field(None, max_length=64)
    types: Optional[str] = Field(None, max_length=2048)
    warehouse_id: Optional[int] = Field(None, gt=0)
    limit: int = Field(500, ge=1, le=2000)

    @model_validator(mode="after")
    def _mutex(self):
        if self.after is not None and self.consumer_group is not None:
            raise ValueError("after and consumer_group are mutually exclusive")
        return self


class SnapshotQuery(BaseModel):

    model_config = ConfigDict(extra="forbid")

    warehouse_id: int = Field(..., gt=0)
    cursor: Optional[str] = Field(None, max_length=2048)
    limit: int = Field(500, ge=1, le=2000)


class AckBody(BaseModel):

    model_config = ConfigDict(extra="forbid")

    consumer_group: str = Field(..., min_length=1, max_length=64)
    cursor: int = Field(..., ge=0, le=9_223_372_036_854_775_807)
