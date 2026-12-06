import asyncio
import logging
import tempfile
from pathlib import Path

from pydantic import ValidationError

from app.board import BoardFailure, BoardJob, BoardNotReady, board_for
from app.core.registry import PortLink, PortRegistry
from app.schema.messages import BoriExceptionMessage, Command, Report, build_report
from app.service.artifact import ArtifactTooLarge, artifact_problem, download_artifact
from app.service.usb_link import device_path

log = logging.getLogger(__name__)


def receive_command(message: dict) -> Command | None:
    if message.get("type") != "command":
        return None
    try:
        return Command.model_validate(message)
    except ValidationError:
        return None


def find_port(registry: PortRegistry, usb_slot: str) -> PortLink | None:
    for link in registry.ports():
        if link.usb_slot == usb_slot:
            return link
    return None


def match_serial(link: PortLink, serial_code: str) -> bool:
    return link.serial_code == serial_code


def check_artifact_size(size: int, limit: int) -> bool:
    return 0 <= size <= limit


def build_bori_exception(
    pi_serial: str,
    usb_slot: str | None,
    code: str,
    message: str | None = None,
    request_id: str | None = None,
) -> BoriExceptionMessage:
    return BoriExceptionMessage(
        pi_serial=pi_serial,
        usb_slot=usb_slot,
        request_id=request_id,
        code=code,
        message=message,
    )


def reject_broken_command(pi_serial: str, message: dict) -> BoriExceptionMessage:
    """명세와 다른 command. 읽을 수 있는 만큼만 requestId 와 usbSlot 을 돌려준다."""
    try:
        Command.model_validate(message)
        problem = "command 형식이 명세와 다릅니다."
    except ValidationError as error:
        fields = [
            f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}" for item in error.errors()
        ]
        problem = "command 형식이 명세와 다릅니다. " + " / ".join(fields)
    log.error(problem)
    request_id = message.get("requestId")
    usb_slot = message.get("usbSlot")
    return build_bori_exception(
        pi_serial,
        usb_slot if isinstance(usb_slot, str) else None,
        "INVALID_COMMAND",
        problem,
        request_id if isinstance(request_id, str) else None,
    )


async def handle_command(
    message: dict,
    *,
    pi_serial: str,
    registry: PortRegistry,
    by_id_dir: Path,
    max_bytes: int,
    report_reader=None,
) -> BoriExceptionMessage | Report | None:
    """command 하나를 처리하고 스프링에 보낼 답을 돌려준다.

    실패하면 BoriException, 보드가 결과를 바로 냈으면 report, 보낼 것이 없으면 None.
    """
    if message.get("type") != "command":
        return None
    command = receive_command(message)
    if command is None:
        return reject_broken_command(pi_serial, message)

    def reject(code: str, reason: str) -> BoriExceptionMessage:
        return build_bori_exception(pi_serial, command.usb_slot, code, reason, command.request_id)

    link = find_port(registry, command.usb_slot)
    if link is None:
        return reject("UNKNOWN_PORT", "파이가 모르는 usbSlot 입니다.")
    if not match_serial(link, command.serial_code):
        return reject("UNKNOWN_PORT", f"이 칸에 꽂힌 보드의 시리얼은 '{link.serial_code}' 입니다.")
    if not link.online:
        return reject("PORT_CLOSED", "보드가 뽑혀 있습니다.")
    if not check_artifact_size(command.payload.size, max_bytes):
        return reject("OVERSIZE", f"size 는 0 이상 {max_bytes}B 이하여야 합니다. (받은 값 {command.payload.size})")

    device = device_path(by_id_dir, command.usb_slot)
    if device is None or not device.exists():
        return reject("PORT_CLOSED", "보드의 장치 파일이 없습니다.")

    with tempfile.TemporaryDirectory() as raw:
        archive = Path(raw) / "artifact"
        try:
            await asyncio.to_thread(
                download_artifact, command.payload.artifact_url, archive, command.payload.size
            )
        except ArtifactTooLarge:
            problem = f"받은 파일이 command 의 size {command.payload.size}B 보다 큽니다."
            log.error(problem)
            return reject("HASH_MISMATCH", problem)
        except (OSError, ValueError) as error:
            log.exception("파일을 받지 못했습니다: %s", command.payload.artifact_url)
            return reject("DOWNLOAD_FAILED", f"artifactUrl 에서 파일을 받지 못했습니다. {error}")
        problem = artifact_problem(archive, command.payload.sha256, command.payload.size)
        if problem is not None:
            log.error(problem)
            return reject("HASH_MISMATCH", problem)
        board = board_for(command.usb_slot)
        job = BoardJob(
            device,
            command.payload.sha256,
            command.payload.size,
            command.payload.exec,
            archive,
            command.usb_slot,
        )
        try:
            payload = await asyncio.to_thread(board.deliver, job)
        except BoardNotReady as error:
            log.error("%s 보드의 %s 단계가 아직 없습니다.", error.kind, error.step)
            return reject("BOARD_NOT_SUPPORTED", f"{error.kind} 보드는 아직 지원하지 않습니다.")
        except BoardFailure as error:
            return reject(error.code, error.message)
        except Exception as error:
            log.exception("보드에 넣다가 예기치 않은 오류가 났습니다.")
            return reject("DEPLOY_FAILED", str(error) or type(error).__name__)
        if report_reader is not None:
            report_reader.skip_to_end(command.usb_slot, device)
    if payload is None:
        return None
    return build_report(pi_serial, command.usb_slot, link.serial_code, payload, command.request_id)
