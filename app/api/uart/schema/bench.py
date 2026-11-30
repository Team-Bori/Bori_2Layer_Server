from typing import Literal

from pydantic import BaseModel

from app.api.uart.schema.memory import Memory


class Bench(BaseModel):
    type: Literal["bench"]
    iterations: int | None = None
    total_us: int | None = None
    avg_us: float | None = None
    min_us: int | None = None
    max_us: int | None = None
    fps: float | None = None
    budget_ms: int | None = None
    heap_before: int | None = None
    heap_after: int | None = None
    memory: Memory | None = None

    model_config = {"extra": "ignore"}
