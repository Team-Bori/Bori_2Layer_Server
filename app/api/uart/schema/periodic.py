from typing import Literal

from pydantic import BaseModel


class Periodic(BaseModel):
    """p 명령의 답. 보드가 5초마다 스스로 내는 metrics 를 켰는지 껐는지."""

    type: Literal["periodic"]
    enabled: bool | None = None
    interval_ms: int | None = None

    model_config = {"extra": "ignore"}
