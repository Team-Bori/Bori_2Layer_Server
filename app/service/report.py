import json
from pathlib import Path

METRIC_KEYS = {"cpuPct", "memPct", "fps", "tempC", "powerW", "errorRate"}
# 줄바꿈 없이 이만큼 쌓이면 정상 보드의 한 줄이 아니다. 버리지 않으면 매번 처음부터 다시 읽는다.
MAX_PENDING_BYTES = 64 * 1024


class ReportReader:
    def __init__(self) -> None:
        self._offset: dict[str, int] = {}

    def skip_to_end(self, usb_slot: str, device: Path) -> None:
        self._offset[usb_slot] = device.stat().st_size if device.exists() else 0

    def read_lines(self, usb_slot: str, device: Path) -> list[bytes]:
        if not device.exists():
            return []
        size = device.stat().st_size
        if usb_slot not in self._offset or size < self._offset[usb_slot]:
            self._offset[usb_slot] = size
            return []
        offset = self._offset[usb_slot]
        if size == offset:
            return []
        with device.open("rb") as port:
            port.seek(offset)
            chunk = port.read(size - offset)
        if not chunk.endswith(b"\n"):
            newline = chunk.rfind(b"\n")
            if newline < 0:
                if len(chunk) > MAX_PENDING_BYTES:
                    self._offset[usb_slot] = size
                return []
            self._offset[usb_slot] = offset + newline + 1
            chunk = chunk[: newline + 1]
        else:
            self._offset[usb_slot] = size
        return chunk.splitlines()

    def read_board_reports(self, usb_slot: str, device: Path) -> list[dict]:
        reports: list[dict] = []
        for line in self.read_lines(usb_slot, device):
            payload = _read_board_report(line)
            if payload is not None:
                reports.append(payload)
        return reports


def _read_board_report(line: bytes) -> dict | None:
    text = line.strip()
    if not text:
        return None
    try:
        body = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(body, dict) or not METRIC_KEYS.intersection(body):
        return None
    return body
