"""ESP32 모델 칸(0x200000)에 BTF1 패키지를 쓰는 단계.

Bori_ESP32/rpi/flash_local_model.sh 가 하는 일을 그대로 옮겼다.
패키지 검증 -> 보드 펌웨어 확인 -> (체크섬이 같으면 건너뜀) -> esptool 기록 -> 부팅 후 체크섬 확인.
"""

import importlib.util
import os
import shlex
import shutil
import struct
import subprocess
import sys
import time
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app.service.uart_exchange import UartCommandError, run_uart_command

MODEL_OFFSET = 0x200000
MODEL_PARTITION_BYTES = 0x200000
FLASH_BAUD = 921600
FLASH_TIMEOUT_SECONDS = 240
BOOT_SETTLE_SECONDS = 3.0
BOOT_TIMEOUT_SECONDS = 20.0

BTF_MAGIC = b"BTF1"
MLP_MAGIC = b"MLP1"
BTF_HEADER_FORMAT = "<4sHHII32sBBHIfI"
BTF_HEADER_SIZE = 64
BTF_VERSION = 1
BTF_FIRMWARE = "tflm_runtime"

# 보드가 패키지를 불러오다 실패하면 info.model.load_error 에 남기는 코드. (Bori_ESP32 docs/PACKAGE_FORMAT.md)
LOAD_ERRORS = {
    "no_package": "모델 칸이 비어 있습니다.",
    "package_invalid": "보드가 패키지를 거부했습니다. 입력·출력이 하나씩이고 패키지의 텐서 정보가 모델과 같아야 합니다.",
    "checksum_mismatch": "보드에 쓴 패키지가 손상됐습니다. 다시 올려 주세요.",
    "unsupported_op": "보드 런타임에 없는 연산(op)을 씁니다. 지원 op만 쓰도록 모델을 바꿔야 합니다.",
    "arena_alloc_failed": "중간 계산 메모리(아레나, 최대 152KB)에 들어가지 않습니다. 입력 크기나 앞쪽 층 채널 수를 줄여야 합니다.",
    "arena_too_small": "패키지의 arena_bytes 가 모자랍니다. 0(자동)으로 다시 만들어야 합니다.",
    "model_crashed": "이 모델을 실행하다 보드가 리셋돼서 불러오지 않았습니다.",
}


class ModelFlashError(Exception):
    """모델 올리기가 어느 단계에서 막혔는지. code 는 report 에 그대로 실린다."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class ModelPackage:
    model_id: str
    firmware: str
    size: int
    checksum: int


def parse_package(data: bytes) -> ModelPackage:
    """보드 펌웨어와 같은 규칙으로 BTF1 패키지를 확인한다. (pc/btf_format.py parse)"""
    magic = data[:4]
    if magic == MLP_MAGIC:
        raise ModelFlashError(
            "unsupported_format",
            "MLP1 모델은 mlp 펌웨어 보드 전용입니다. 이 보드는 tflm_runtime 이라 올릴 수 없습니다.",
        )
    if magic != BTF_MAGIC:
        raise ModelFlashError("invalid_package", _not_a_package(data))
    if len(data) < BTF_HEADER_SIZE:
        raise ModelFlashError("invalid_package", "모델 패키지 헤더가 잘렸습니다.")
    _, version, header_size, total, crc, raw_id, _task, _sections, _dim, _arena, _param, _flags = struct.unpack_from(
        BTF_HEADER_FORMAT, data
    )
    if version != BTF_VERSION:
        raise ModelFlashError("invalid_package", f"지원하지 않는 패키지 버전입니다: {version}")
    if header_size < BTF_HEADER_SIZE or total < header_size or total > len(data):
        raise ModelFlashError("invalid_package", f"패키지 크기가 맞지 않습니다. (헤더 {total}B, 파일 {len(data)}B)")
    if total > MODEL_PARTITION_BYTES:
        raise ModelFlashError("oversize", f"모델이 {total}B 라서 모델 칸({MODEL_PARTITION_BYTES}B)에 들어가지 않습니다.")
    if len(data) != total:
        raise ModelFlashError("invalid_package", f"파일은 {len(data)}B 인데 헤더는 {total}B 라고 합니다.")
    actual = zlib.crc32(data[16:total]) & 0xFFFFFFFF
    if actual != crc:
        raise ModelFlashError("invalid_package", f"crc32 가 다릅니다. (헤더 0x{crc:08x}, 실제 0x{actual:08x})")
    if b"\0" not in raw_id:
        raise ModelFlashError("invalid_package", "model_id 가 NUL 로 끝나지 않습니다.")
    model_id = raw_id.split(b"\0", 1)[0].decode("ascii", "replace")
    return ModelPackage(model_id=model_id, firmware=BTF_FIRMWARE, size=total, checksum=crc)


def _not_a_package(data: bytes) -> str:
    """사용자가 올린 파일에서 흔히 나오는 경우를 골라 알려 준다."""
    head = data[:64].lstrip()
    if head.startswith(b"version https://git-lfs"):
        return "Git LFS 포인터 파일입니다. 패키지를 LFS 없이 일반 Git 으로 커밋해야 합니다."
    if head[:1] == b"<":
        return "HTML 페이지입니다. 저장소 화면이 아니라 파일 링크(raw)를 넘겨야 합니다."
    if data[4:8] == b"TFL3":
        return "tflite 파일 그대로입니다. bori_package.py build 로 BTF1 패키지를 만들어야 합니다."
    return "모델 패키지가 아닙니다. (BTF1 매직이 없습니다)"


def load_failure(info: dict) -> tuple[str, str] | None:
    """보드가 부팅하며 모델을 불러오지 못했다면 (load_error 코드, 설명)."""
    model = info.get("model")
    if not isinstance(model, dict) or model.get("loaded") is not False:
        return None
    code = model.get("load_error")
    if not isinstance(code, str) or not code:
        return None
    return code, LOAD_ERRORS.get(code, "보드가 모델을 불러오지 못했습니다.")


def loaded_checksum(info: dict) -> int | None:
    """보드 info 응답에서 지금 올라간 모델의 체크섬을 읽는다. 모델이 없으면 None."""
    model = info.get("model")
    if not isinstance(model, dict) or model.get("loaded") is not True:
        return None
    raw = model.get("checksum")
    try:
        return int(raw, 16) if isinstance(raw, str) else None
    except ValueError:
        return None


def find_esptool() -> list[str]:
    override = os.environ.get("ESPTOOL_BIN", "").strip()
    if override:
        return shlex.split(override)
    for name in ("esptool", "esptool.py"):
        found = shutil.which(name)
        if found:
            return [found]
    if importlib.util.find_spec("esptool") is not None:
        return [sys.executable, "-m", "esptool"]
    venv = Path.home() / "esptool-venv" / "bin" / "esptool"
    if venv.exists():
        return [str(venv)]
    raise ModelFlashError("esptool_missing", "esptool 을 찾지 못했습니다. 파이에서 pip install esptool 이 필요합니다.")


def write_model(
    device: Path,
    package_file: Path,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> None:
    command = [
        *find_esptool(),
        "--chip",
        "esp32",
        "-p",
        str(device),
        "-b",
        str(FLASH_BAUD),
        "write_flash",
        "--flash_mode",
        "dio",
        "--flash_size",
        "detect",
        hex(MODEL_OFFSET),
        str(package_file),
    ]
    try:
        done = runner(command, capture_output=True, text=True, timeout=FLASH_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as error:
        raise ModelFlashError("flash_timeout", f"플래시 쓰기가 {FLASH_TIMEOUT_SECONDS}초 안에 끝나지 않았습니다.") from error
    except OSError as error:
        raise ModelFlashError("esptool_missing", f"esptool 을 실행하지 못했습니다: {error}") from error
    if done.returncode != 0:
        tail = (done.stderr or done.stdout or "").strip().splitlines()[-3:]
        raise ModelFlashError("flash_failed", "플래시 쓰기에 실패했습니다. " + " / ".join(tail))


def wait_for_model(
    device: Path,
    checksum: int,
    *,
    run: Callable[[Path, str], dict] = run_uart_command,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    settle: float = BOOT_SETTLE_SECONDS,
    timeout: float = BOOT_TIMEOUT_SECONDS,
) -> dict:
    """쓴 뒤 보드가 다시 부팅해 같은 체크섬의 모델을 올렸는지 info 로 확인한다."""
    sleep(settle)
    deadline = clock() + timeout
    problem = "보드가 응답하지 않습니다."
    while True:
        try:
            info = run(device, "m")
        except (UartCommandError, OSError, ValueError) as error:
            problem = str(error)
        else:
            if loaded_checksum(info) == checksum:
                return info
            failure = load_failure(info)
            if failure:
                code, reason = failure
                raise ModelFlashError("model_load_failed", f"{reason} (보드 코드 {code})")
            problem = "보드가 올라온 모델의 체크섬이 쓴 패키지와 다릅니다."
        if clock() >= deadline:
            raise ModelFlashError("boot_check_failed", f"쓴 뒤 부팅 확인에 실패했습니다. {problem}")
        sleep(1.0)


def deploy_model(
    device: Path,
    package_file: Path,
    *,
    info_command: Callable[[Path, str], dict] = run_uart_command,
    writer: Callable[[Path, Path], None] = write_model,
    waiter: Callable[[Path, int], dict] = wait_for_model,
) -> dict:
    """패키지를 보드 모델 칸에 넣고 부팅 후 info 를 돌려준다. 이미 같은 모델이면 쓰지 않는다."""
    package = parse_package(package_file.read_bytes())
    try:
        info = info_command(device, "m")
    except (UartCommandError, OSError, ValueError) as error:
        raise ModelFlashError("board_silent", f"보드가 응답하지 않아 펌웨어를 확인하지 못했습니다. {error}") from error
    firmware = info.get("firmware_id")
    if isinstance(firmware, str) and firmware and firmware != package.firmware:
        raise ModelFlashError(
            "firmware_mismatch",
            f"이 모델은 '{package.firmware}' 펌웨어용인데 보드는 '{firmware}' 를 쓰고 있습니다.",
        )
    if loaded_checksum(info) == package.checksum:
        return info
    writer(device, package_file)
    return waiter(device, package.checksum)
