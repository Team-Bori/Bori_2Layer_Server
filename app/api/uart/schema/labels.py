from typing import Literal

from pydantic import BaseModel


class Labels(BaseModel):
    type: Literal["labels"]
    count: int | None = None
    labels: list[str] | None = None
    shown: int | None = None
    truncated: bool | None = None

    model_config = {"extra": "ignore"}
