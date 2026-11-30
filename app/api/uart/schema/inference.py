from typing import Any, Literal

from pydantic import BaseModel

from app.api.uart.schema.memory import Memory


class Inference(BaseModel):
    type: Literal["inference"]
    input: str | None = None
    task: str | None = None
    pred: int | None = None
    label: str | None = None
    score: float | None = None
    expected: Any = None
    correct: bool | None = None
    latency_us: int | None = None
    output: list[float] | None = None
    output_count: int | None = None
    abs_err: float | None = None
    memory: Memory | None = None

    model_config = {"extra": "ignore"}
