from app.api.uart.schema.bench import Bench
from app.api.uart.schema.error import Error
from app.api.uart.schema.eval import Eval
from app.api.uart.schema.info import Info
from app.api.uart.schema.inference import Inference
from app.api.uart.schema.labels import Labels
from app.api.uart.schema.memory import Memory
from app.api.uart.schema.periodic import Periodic

UartMessage = Info | Inference | Bench | Eval | Labels | Periodic | Error

__all__ = [
    "Bench",
    "Error",
    "Eval",
    "Info",
    "Inference",
    "Labels",
    "Memory",
    "Periodic",
    "UartMessage",
]
