from pydantic import BaseModel


class Memory(BaseModel):
    heap_free: int | None = None
    heap_min_free: int | None = None
    heap_total: int | None = None
    internal_free: int | None = None
    stack_free: int | None = None

    model_config = {"extra": "ignore"}
