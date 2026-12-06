import logging
from pathlib import Path

from app.api.uart.presentation import decode_line, encode_command
from app.board.final_board import BoardFailure, BoardJob, BoardNotReady, FinalBoard
from app.service.model_archive import ArchiveError, extract_board_file
from app.service.model_flash import MODEL_PARTITION_BYTES, ModelFlashError
from app.service.report import ReportReader
from app.service.uart_exchange import (
    UartBoardError,
    UartCommandError,
    uart_command_from_exec,
    uart_message_to_report_payload,
)

log = logging.getLogger(__name__)

# 모델 칸 초과는 접수 단계의 OVERSIZE(파일 상한)와 다른 이유라 코드를 나눈다.
_MODEL_CODES = {"oversize": "MODEL_OVERSIZE"}

# 보드가 명령을 거절하며 준 코드 중 이유가 분명한 것. 나머지는 UART_FAILED 로 올린다.
_BOARD_CODES = {
    "model_not_loaded": "MODEL_NOT_LOADED",
    "no_eval_samples": "NO_EVAL_SAMPLES",
    "invoke_failed": "INVOKE_FAILED",
}

# 펌웨어 종류 → 그 펌웨어가 읽는 모델 패키지 형식
_PACKAGE_FORMATS = {"tflm_runtime": "BTF1", "mlp": "MLP1"}

# 정확도를 잴 수 없다는 뜻의 거절. unknown_command 는 a 명령이 없는 펌웨어(mlp)다.
_NO_ACCURACY = {"no_eval_samples", "unknown_command"}


def _exception_code(flash_code: str) -> str:
    return _MODEL_CODES.get(flash_code, flash_code.upper())


class UartRuntimeBoard(FinalBoard):
    """한 바이트 명령(m/i/b/a/l/p)과 JSON 한 줄로 말하는 Bori 펌웨어 보드.

    기종마다 다른 것은 두 가지뿐이다: 명령을 주고받는 법(_exchange)과 모델을 쓰는 법(_write_model).
    """

    # 저장소 zip 에서 꺼낼 수 있는 패키지의 상한. 보드별 모델 칸 크기는 _write_model 이 다시 본다.
    max_package_bytes = MODEL_PARTITION_BYTES
    # 보드가 m 에 board_id 를 주지 않을 때 쓰는 이름
    default_board_id: str | None = None

    def _exchange(self, device: Path, command: str) -> dict:
        """명령 한 글자를 보내고 답 한 줄을 받는다."""
        raise BoardNotReady(self.kind, "exchange")

    def _model_region_bytes(self, board_id: str | None, info: dict) -> int | None:
        """보드가 모델 칸 크기를 알려 주지 않을 때 기종별로 아는 값."""
        return None

    def describe(self, device: Path) -> dict | None:
        try:
            info = self._exchange(device, "m")
        except (UartCommandError, OSError, ValueError, BoardNotReady):
            return None
        board = info.get("board") if isinstance(info.get("board"), dict) else {}
        model = info.get("model") if isinstance(info.get("model"), dict) else {}
        firmware = info.get("firmware_id") if isinstance(info.get("firmware_id"), str) else None
        board_id = board.get("board_id") if isinstance(board.get("board_id"), str) else self.default_board_id
        region = model.get("partition_bytes")
        if not isinstance(region, int) or region <= 0:
            region = self._model_region_bytes(board_id, info)
        spec = {
            "boardId": board_id,
            "chip": board.get("chip") if isinstance(board.get("chip"), str) else None,
            "firmwareId": firmware,
            "modelFormat": _PACKAGE_FORMATS.get(firmware or ""),
            "modelRegionBytes": region,
        }
        return {key: value for key, value in spec.items() if value is not None}

    def _write_model(self, device: Path, package: Path) -> dict:
        """검증한 패키지를 모델 칸에 쓰고, 다시 부팅한 보드의 info 를 돌려준다."""
        raise BoardNotReady(self.kind, "place_model")

    def deliver(self, job: BoardJob) -> dict:
        command = uart_command_from_exec(job.exec_info)
        if command is not None:
            return self._run_uart_command(job, command)
        return self.place_model(job)

    def place_model(self, job: BoardJob) -> dict:
        """패키지를 모델 칸에 쓴다. 끝나면 보드 info 를 report payload 로 돌려준다."""
        info = self._flash(job.device, job.file_path)
        return uart_message_to_report_payload(info)

    def _flash(self, device: Path, package: Path) -> dict:
        try:
            return self._write_model(device, package)
        except ModelFlashError as error:
            log.error("모델 올리기 실패(%s): %s", error.code, error.message)
            raise BoardFailure(_exception_code(error.code), error.message) from error
        except (UartCommandError, OSError, ValueError) as error:
            log.exception("모델 올리기 중 예기치 않은 오류")
            raise BoardFailure("DEPLOY_FAILED", str(error)) from error

    def install(self, device: Path, archive: Path, workdir: Path, folder: str = "") -> None:
        """저장소 zip 의 bori.yaml 이 가리키는 모델 패키지를 모델 칸에 쓴다. 펌웨어 자체는 쓰지 않는다."""
        package = workdir / "model.bin"
        try:
            extract_board_file(archive, package, self.max_package_bytes, folder)
        except ArchiveError as error:
            raise BoardFailure("INVALID_PACKAGE", str(error)) from error
        self._flash(device, package)

    def sample(self, device: Path) -> dict:
        body = self._ask(device, "i")
        latency = body.get("latency_us")
        memory = body.get("memory") if isinstance(body.get("memory"), dict) else {}
        total, free = memory.get("heap_total"), memory.get("heap_free")
        result: dict = {"fps": None, "latencyMs": None, "memPct": None}
        if isinstance(latency, (int, float)) and latency > 0:
            result["fps"] = round(1_000_000.0 / latency, 3)
            result["latencyMs"] = round(latency / 1000.0, 3)
        if isinstance(total, (int, float)) and total > 0 and isinstance(free, (int, float)):
            result["memPct"] = round((1.0 - free / total) * 100.0, 2)
        label = body.get("label")
        if label is not None:
            shown = f"{label} {body.get('score')}"
        elif body.get("output") is None and body.get("pred") is not None:
            shown = f"pred {body.get('pred')}"
        else:
            shown = f"output {body.get('output')}"
        result["line"] = f"{result['latencyMs']} ms · {shown}"
        return result

    def evaluate(self, device: Path) -> float | None:
        try:
            body = self._exchange(device, "a")
        except UartBoardError as error:
            if error.code in _NO_ACCURACY:
                return None
            raise BoardFailure(_BOARD_CODES.get(error.code, "UART_FAILED"), str(error)) from error
        except (UartCommandError, OSError, ValueError) as error:
            raise BoardFailure("UART_FAILED", str(error)) from error
        accuracy = body.get("accuracy")
        return round(accuracy * 100.0, 2) if isinstance(accuracy, (int, float)) else None

    def _ask(self, device: Path, command: str) -> dict:
        try:
            return self._exchange(device, command)
        except UartBoardError as error:
            raise BoardFailure(_BOARD_CODES.get(error.code, "UART_FAILED"), str(error)) from error
        except (UartCommandError, OSError, ValueError) as error:
            raise BoardFailure("UART_FAILED", str(error)) from error

    def _run_uart_command(self, job: BoardJob, command: str) -> dict:
        try:
            body = self._exchange(job.device, command)
        except UartBoardError as error:
            log.error("uart %s 를 보드가 거절했습니다: %s", command, error)
            raise BoardFailure(_BOARD_CODES.get(error.code, "UART_FAILED"), str(error)) from error
        except (UartCommandError, OSError, ValueError) as error:
            log.error("uart %s 실패: %s", command, error)
            raise BoardFailure("UART_FAILED", str(error)) from error
        return uart_message_to_report_payload(body)

    def invoke(self, command: str) -> bytes:
        """m, i, b, a 를 한 바이트로 만든다. 포트에는 쓰지 않는다."""
        return encode_command(command)

    def read_reports(self, reader: ReportReader, usb_slot: str, device: Path) -> list[dict]:
        reports: list[dict] = []
        for line in reader.read_lines(usb_slot, device):
            message = decode_line(line)
            if message is None:
                continue
            reports.append(uart_message_to_report_payload(message.model_dump(exclude_unset=True)))
        return reports
