from typing import Literal

from pydantic import BaseModel


class Error(BaseModel):
    type: Literal["error"]
    code: str | None = None
    message: str | None = None
    seq: int | None = None

    model_config = {"extra": "ignore"}
