import json

from pydantic import BaseModel, ValidationError

from app.api.uart.schema import Bench, Error, Eval, Info, Inference, Labels, Periodic, UartMessage

_COMMAND_RESPONSE = {
    "m": "info",
    "i": "inference",
    "b": "bench",
    "a": "eval",
    "l": "labels",
    "p": "periodic",
}

_BY_TYPE: dict[str, type[BaseModel]] = {
    "info": Info,
    "inference": Inference,
    "bench": Bench,
    "eval": Eval,
    "labels": Labels,
    "periodic": Periodic,
    "error": Error,
}


def encode_command(command: str) -> bytes:
    if command not in _COMMAND_RESPONSE:
        raise ValueError(command)
    return command.encode("ascii")


def decode_line(line: bytes | str) -> UartMessage | None:
    text = line.decode("utf-8", "replace") if isinstance(line, bytes) else line
    text = text.strip()
    if not text.startswith("{"):
        return None
    try:
        body = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(body, dict):
        return None
    message_type = body.get("type")
    if not isinstance(message_type, str):
        return None
    model = _BY_TYPE.get(message_type)
    if model is None:
        return None
    try:
        return model.model_validate(body)
    except ValidationError:
        return None
