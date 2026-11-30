from typing import Any, Literal

from pydantic import BaseModel

from app.api.uart.schema.memory import Memory


class Info(BaseModel):
    type: Literal["info"]
    proto: int | None = None
    firmware_id: str | None = None
    board: dict[str, Any] | None = None
    baud: int | None = None
    registered_ops: int | None = None
    supported_models: list[str] | None = None
    model: dict[str, Any] | None = None
    memory: Memory | None = None

    model_config = {"extra": "ignore"}
