from typing import Literal

from pydantic import BaseModel

from app.api.uart.schema.memory import Memory


class Eval(BaseModel):
    type: Literal["eval"]
    source: str | None = None
    model: str | None = None
    task: str | None = None
    samples: int | None = None
    labeled: int | None = None
    correct: int | None = None
    accuracy: float | None = None
    invoke_errors: int | None = None
    error_rate: float | None = None
    total_us: int | None = None
    avg_us: float | None = None
    min_us: int | None = None
    max_us: int | None = None
    wall_ms: int | None = None
    mean_abs_err: float | None = None
    memory: Memory | None = None

    model_config = {"extra": "ignore"}
