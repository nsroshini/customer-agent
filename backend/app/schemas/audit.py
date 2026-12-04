from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    actor_user_id: int | None
    action: str
    resource_type: str | None
    resource_id: str | None
    outcome: str
    details_json: dict[str, Any] | None
    chain_seq: int | None
    row_hash: str | None
