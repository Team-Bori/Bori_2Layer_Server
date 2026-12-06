import json
import os
import select
import time
from pathlib import Path

import termios

from app.api.uart.presentation import decode_line, encode_command

_COMMAND_TIMEOUT = {
    "m": 2.0,
    "i": 2.0,
    "b": 5.0,
    "a": 45.0,
    "l": 2.0,
    "p": 2.0,
}

_RESPONSE_TYPE = {
    "m": "info",
    "i": "inference",
    "b": "bench",
    "a": "eval",
    "l": "labels",
    "p": "periodic",
}


class UartCommandError(Exception):
    pass


class UartBoardError(UartCommandError):
    """보드가 명령을 받았지만 할 수 없다고 답했다. (펌웨어 PROTOCOL_v2 의 error)"""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"보드가 거절했습니다({code}). {message}".strip())


# 명령에 대한 답으로만 나오는 error. 부팅 때 스스로 내는 error(모델 로드 실패 등)는 명령의 답이 아니라서 넣지 않는다.
# unknown_command 도 넣지 않는다: 실제 보드에서 포트를 여는 순간 잡음 한 글자가 들어가 이 error 가 먼저 오고,
# 그 뒤에 우리가 보낸 명령의 답이 정상으로 온다. (2026-11-28 실기에서 확인)
_COMMAND_ERRORS = {"model_not_loaded", "no_eval_samples", "invoke_failed"}


def _refuses_our_letter(body: dict, letter: str) -> bool:
    """펌웨어가 우리가 보낸 글자를 모르는 명령이라고 답했는가. 잡음 글자에 대한 답은 해당하지 않는다."""
    if body.get("type") != "error" or body.get("code") != "unknown_command":
        return False
    return f"got '{letter}'" in (body.get("message") or "")


def uart_command_from_exec(exec_info: dict) -> str | None:
    kind = exec_info.get("kind")
    if kind not in ("esp32Uart", "esp32Demo"):
        return None
    command = exec_info.get("command")
    if not isinstance(command, str):
        return None
    command = command.strip().lower()
    if command not in _COMMAND_TIMEOUT:
        return None
    return command


# 포트를 막 열었을 때 USB 시리얼 칩이 아직 받을 준비가 안 됐으면 비블로킹 쓰기가 EAGAIN 을 낸다.
# 잠깐 기다리면 들어간다. (2026-12-06 ESP32 CH9102 에서 배포가 BOARD_SILENT 로 실패)
_WRITE_RETRY_SECONDS = 1.0
_WRITE_RETRY_STEP = 0.05


def _write_command(fd: int, letter: str, device: Path) -> None:
    deadline = time.monotonic() + _WRITE_RETRY_SECONDS
    while True:
        try:
            os.write(fd, letter.encode("ascii"))
            return
        except BlockingIOError as error:
            if time.monotonic() >= deadline:
                raise UartCommandError(f"{device.name} 에 명령을 쓰지 못했습니다 (포트가 계속 바쁩니다). {error}") from error
            time.sleep(_WRITE_RETRY_STEP)


def run_uart_command(device: Path, command: str) -> dict:
    letter = command.strip().lower()
    encode_command(letter)
    expected = _RESPONSE_TYPE[letter]
    timeout = _COMMAND_TIMEOUT[letter]
    fd = os.open(device, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        try:
            _configure_serial(fd)
            termios.tcflush(fd, termios.TCIOFLUSH)
        except termios.error as error:
            # termios.error 는 OSError 가 아니라서 따로 잡지 않으면 UART 실패로 분류되지 않는다.
            raise UartCommandError(f"{device.name} 을 시리얼 포트로 설정하지 못했습니다. {error}") from error
        _write_command(fd, letter, device)
        deadline = time.monotonic() + timeout
        buffer = b""
        while time.monotonic() < deadline:
            ready, _, _ = select.select([fd], [], [], 0.1)
            if not ready:
                continue
            try:
                chunk = os.read(fd, 4096)
            except BlockingIOError:
                continue
            if not chunk:
                break
            buffer += chunk
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                message = decode_line(line)
                if message is None:
                    continue
                body = message.model_dump(exclude_unset=True)
                if body.get("type") == expected:
                    return body
                # 기다려도 다른 답은 오지 않는다. 시간 초과까지 끌지 않고 보드가 준 이유를 바로 올린다.
                if body.get("type") == "error" and body.get("code") in _COMMAND_ERRORS:
                    raise UartBoardError(body["code"], body.get("message") or "")
                if _refuses_our_letter(body, letter):
                    raise UartBoardError("unknown_command", body.get("message") or "")
        raise UartCommandError(f"{letter}: {expected} 응답이 {timeout}s 안에 오지 않았습니다.")
    finally:
        os.close(fd)


def uart_message_to_report_payload(body: dict) -> dict:
    payload = {
        "cpuPct": None,
        "memPct": None,
        "fps": None,
        "tempC": None,
        "powerW": None,
        "errorRate": None,
    }
    message_type = body.get("type")
    if message_type == "bench":
        payload["fps"] = body.get("fps")
    elif message_type == "inference":
        latency = body.get("latency_us")
        if isinstance(latency, (int, float)) and latency > 0:
            payload["fps"] = 1_000_000.0 / float(latency)
    elif message_type == "eval":
        accuracy = body.get("accuracy")
        if isinstance(accuracy, (int, float)):
            payload["errorRate"] = max(0.0, (1.0 - float(accuracy)) * 100.0)
        avg_us = body.get("avg_us")
        if isinstance(avg_us, (int, float)) and avg_us > 0:
            payload["fps"] = 1_000_000.0 / float(avg_us)
    elif message_type == "info":
        memory = body.get("memory")
        if isinstance(memory, dict):
            heap_total = memory.get("heap_total")
            heap_free = memory.get("heap_free")
            if isinstance(heap_total, (int, float)) and heap_total > 0 and isinstance(heap_free, (int, float)):
                payload["memPct"] = round((1.0 - float(heap_free) / float(heap_total)) * 100.0, 2)
    payload["uart"] = body
    return payload


def _configure_serial(fd: int) -> None:
    attrs = termios.tcgetattr(fd)
    attrs[0] = 0
    attrs[1] = 0
    attrs[2] = attrs[2] & ~(termios.PARENB | termios.CSTOPB | termios.CSIZE)
    attrs[2] |= termios.CS8
    attrs[3] = attrs[3] & ~(termios.ECHO | termios.ICANON | termios.ISIG | termios.IEXTEN)
    attrs[3] &= ~(termios.IXON | termios.IXOFF | termios.IXANY)
    attrs[6][termios.VMIN] = 0
    attrs[6][termios.VTIME] = 0
    speed = termios.B115200
    attrs[4] = speed
    attrs[5] = speed
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
