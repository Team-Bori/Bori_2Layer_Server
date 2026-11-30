import json
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path

from app.board import board_for
from app.core.registry import PortRegistry
from app.schema.messages import BoriExceptionMessage, build_report
from app.service.command import build_bori_exception, find_port, handle_command
from app.service.report import ReportReader
from app.service.usb_link import device_path

log = logging.getLogger(__name__)

Send = Callable[[str], Awaitable[None]]


async def on_command(
    raw: str,
    *,
    send: Send,
    pi_serial: str,
    registry: PortRegistry,
    by_id_dir: Path,
    max_bytes: int,
    report_reader: ReportReader,
) -> None:
    try:
        try:
            message = json.loads(raw)
        except json.JSONDecodeError:
            log.error("스프링 메시지가 JSON이 아닙니다.")
            message = None
        if not isinstance(message, dict):
            rejection = build_bori_exception(pi_serial, None, "INVALID_COMMAND", "메시지가 JSON 객체가 아닙니다.")
            await send(rejection.model_dump_json(by_alias=True))
            return
        reply = await handle_command(
            message,
            pi_serial=pi_serial,
            registry=registry,
            by_id_dir=by_id_dir,
            max_bytes=max_bytes,
            report_reader=report_reader,
        )
        if reply is not None:
            await send(reply.model_dump_json(by_alias=True))
        if message.get("type") != "command" or isinstance(reply, BoriExceptionMessage):
            return
        usb_slot = message.get("usbSlot")
        if not isinstance(usb_slot, str) or not usb_slot:
            return
        link = find_port(registry, usb_slot)
        if link is None:
            return
        device = device_path(by_id_dir, usb_slot)
        if device is None or not device.exists():
            return
        board = board_for(usb_slot)
        for payload in board.read_reports(report_reader, usb_slot, device):
            report = build_report(pi_serial, usb_slot, link.serial_code, payload)
            await send(report.model_dump_json(by_alias=True))
    except Exception:
        log.exception("command 처리 중 오류가 났습니다. 소켓은 유지합니다.")
