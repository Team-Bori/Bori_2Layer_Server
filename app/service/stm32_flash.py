"""STM32 모델 칸에 모델 패키지를 쓰는 단계.

STM32 파트가 준 Bori_STM32/rpi 의 flash_local_model.sh · stm32_deploy.py 가 하는 일을 그대로 옮겼다.
보드 확인 -> 패키지 검증 -> (체크섬이 같으면 건너뜀) -> openocd 기록·검증·리셋 -> 부팅 후 체크섬 확인.
"""

import os
import shlex
import shutil
import struct
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app.service.model_flash import (
    BTF_MAGIC,
    MLP_MAGIC,
    ModelFlashError,
    ModelPackage,
    loaded_checksum,
    parse_package,
    wait_for_model,
)
from app.service.uart_exchange import UartCommandError, run_uart_command

FLASH_TIMEOUT_SECONDS = 300
OPENOCD_INTERFACE = "interface/stlink-dap.cfg"

MLP_HEADER_FORMAT = "<4sIHHHHffffIIIII"
MLP_HEADER_SIZE = struct.calcsize(MLP_HEADER_FORMAT)
MLP_DIMS = (64, 16, 10)
MLP_FIRMWARE = "mlp"


@dataclass(frozen=True)
class Layout:
    """보드별 플래시 배치. Bori_STM32/rpi/boards.conf 에서 옮겼다 (그 파일은 링커 스크립트에서 생성된다)."""

    target: str
    model_start: int
    model_bytes: int
    tflm: bool
    # by-id 에 보이는 ST-LINK 가 이 보드 자신의 것인가. 아니면(브리지·외부 어댑터) 그 시리얼로 구우면 다른 칩에 쓴다.
    onboard_stlink: bool = True


LAYOUTS: dict[str, Layout] = {
    "nucleo_f767zi": Layout("stm32f7x", 0x08080000, 1572864, True),
    "stm32f469i_disco": Layout("stm32f4x", 0x08080000, 1572864, True),
    "stm32l476g_disco": Layout("stm32l4x", 0x08060000, 655360, True),
    "nucleo_l476rg": Layout("stm32l4x", 0x08060000, 655360, True),
    "nucleo_f446re": Layout("stm32f4x", 0x08040000, 262144, True),
    "nucleo_f103rb": Layout("stm32f1x", 0x0801C000, 16384, False),
    "f4xx_f407ve": Layout("stm32f4x", 0x08040000, 262144, True, onboard_stlink=False),
    "stm32f411e_disco": Layout("stm32f4x", 0x08040000, 262144, True, onboard_stlink=False),
    "stm32f4_discovery": Layout("stm32f4x", 0x08060000, 655360, True, onboard_stlink=False),
    "dragon_f103vc": Layout("stm32f1x", 0x08030000, 65536, False, onboard_stlink=False),
}


def fnv1a32(data: bytes) -> int:
    value = 2166136261
    for byte in data:
        value = ((value ^ byte) * 16777619) & 0xFFFFFFFF
    return value


def parse_mlp_package(data: bytes) -> ModelPackage:
    """mlp 펌웨어가 읽는 MLP1 파일을 확인한다. (Bori_ESP32 pc/model_format.py)"""
    if len(data) < MLP_HEADER_SIZE:
        raise ModelFlashError("invalid_package", "MLP1 모델 헤더가 잘렸습니다.")
    fields = struct.unpack_from(MLP_HEADER_FORMAT, data)
    version, dims, sizes, checksum = fields[1], fields[2:5], fields[10:14], fields[14]
    if version != 1:
        raise ModelFlashError("invalid_package", f"지원하지 않는 MLP1 버전입니다: {version}")
    if dims != MLP_DIMS:
        raise ModelFlashError("invalid_package", f"MLP1 모델은 64-16-10 이어야 합니다. (받은 값 {dims})")
    if len(data) != MLP_HEADER_SIZE + sum(sizes):
        raise ModelFlashError("invalid_package", f"MLP1 파일 크기가 헤더와 다릅니다. ({len(data)}B)")
    actual = fnv1a32(data[MLP_HEADER_SIZE:])
    if actual != checksum:
        raise ModelFlashError("invalid_package", f"체크섬이 다릅니다. (헤더 0x{checksum:08x}, 실제 0x{actual:08x})")
    return ModelPackage(model_id="mlp_64_16_10_int8", firmware=MLP_FIRMWARE, size=len(data), checksum=checksum)


def parse_for_board(data: bytes, board_id: str, layout: Layout) -> ModelPackage:
    """이 보드에 넣을 수 있는 패키지인지 쓰기 전에 본다."""
    magic = data[:4]
    if layout.tflm:
        # MLP1 이면 parse_package 가 UNSUPPORTED_FORMAT 으로 거절한다
        package = parse_package(data)
    elif magic == BTF_MAGIC:
        raise ModelFlashError(
            "unsupported_format",
            f"{board_id} 는 플래시가 작아 TFLite Micro 가 없습니다. MLP1 모델만 넣을 수 있습니다.",
        )
    elif magic == MLP_MAGIC:
        package = parse_mlp_package(data)
    else:
        raise ModelFlashError("invalid_package", "모델 패키지가 아닙니다. (MLP1 매직이 없습니다)")
    if package.size > layout.model_bytes:
        raise ModelFlashError(
            "oversize",
            f"모델이 {package.size}B 라서 {board_id} 의 모델 칸({layout.model_bytes}B)에 들어가지 않습니다.",
        )
    return package


def find_openocd() -> list[str]:
    override = os.environ.get("OPENOCD_BIN", "").strip()
    if override:
        return shlex.split(override)
    found = shutil.which("openocd")
    if found:
        return [found]
    raise ModelFlashError("flash_failed", "openocd 를 찾지 못했습니다. 파이에서 sudo apt install openocd 가 필요합니다.")


def write_stm32_model(
    layout: Layout,
    stlink_serial: str,
    package_file: Path,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> None:
    """openocd 로 모델 칸에 쓰고 검증한 뒤 보드를 리셋한다. 필요한 섹터는 openocd 가 지운다."""
    if not stlink_serial:
        # 시리얼 없이 부르면 openocd 가 아무 ST-LINK 나 잡아 다른 보드에 쓸 수 있다
        raise ModelFlashError("flash_failed", "이 보드의 ST-LINK 시리얼을 알 수 없어 쓰지 않았습니다.")
    command = [
        *find_openocd(),
        "-f",
        OPENOCD_INTERFACE,
        "-c",
        f"adapter serial {stlink_serial}",
        # 디버그 서버를 끈다. 켜 두면 두 보드를 동시에 쓸 때 두 번째가 포트(3333 등)를 못 잡는다.
        "-c",
        "gdb_port disabled",
        "-c",
        "tcl_port disabled",
        "-c",
        "telnet_port disabled",
        "-f",
        f"target/{layout.target}.cfg",
        "-c",
        f"program {{{package_file.resolve().as_posix()}}} 0x{layout.model_start:08X} verify reset exit",
    ]
    try:
        done = runner(command, capture_output=True, text=True, timeout=FLASH_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as error:
        raise ModelFlashError("flash_timeout", f"플래시 쓰기가 {FLASH_TIMEOUT_SECONDS}초 안에 끝나지 않았습니다.") from error
    except OSError as error:
        raise ModelFlashError("flash_failed", f"openocd 를 실행하지 못했습니다: {error}") from error
    output = (done.stdout or "") + (done.stderr or "")
    clean = output.replace("Error: libusb_open() failed", "")
    verified = "Verified OK" in output or "verified" in output.lower()
    if done.returncode != 0 or "Error" in clean or not verified:
        tail = output.strip().splitlines()[-3:]
        raise ModelFlashError("flash_failed", "플래시 쓰기에 실패했습니다. " + " / ".join(tail))


def deploy_stm32_model(
    device: Path,
    package_file: Path,
    stlink_serial: str,
    *,
    info_command: Callable[[Path, str], dict] = run_uart_command,
    writer: Callable[[Layout, str, Path], None] = write_stm32_model,
    waiter: Callable[..., dict] = wait_for_model,
) -> dict:
    """패키지를 보드 모델 칸에 넣고 부팅 후 info 를 돌려준다. 이미 같은 모델이면 쓰지 않는다."""
    try:
        info = info_command(device, "m")
    except (UartCommandError, OSError, ValueError) as error:
        raise ModelFlashError("board_silent", f"보드가 응답하지 않아 기종을 확인하지 못했습니다. {error}") from error
    board = info.get("board")
    board_id = board.get("board_id") if isinstance(board, dict) else None
    layout = LAYOUTS.get(board_id) if isinstance(board_id, str) else None
    if layout is None:
        raise ModelFlashError("board_not_supported", f"모델 칸 위치를 모르는 STM32 보드입니다. (board_id {board_id})")
    if not layout.onboard_stlink:
        raise ModelFlashError(
            "board_not_supported",
            f"{board_id} 는 시리얼과 굽는 ST-LINK 가 따로라서 아직 자동으로 쓰지 않습니다.",
        )
    package = parse_for_board(package_file.read_bytes(), board_id, layout)
    firmware = info.get("firmware_id")
    if isinstance(firmware, str) and firmware and firmware != package.firmware:
        raise ModelFlashError(
            "firmware_mismatch",
            f"이 모델은 '{package.firmware}' 펌웨어용인데 보드는 '{firmware}' 를 쓰고 있습니다.",
        )
    if loaded_checksum(info) == package.checksum:
        return info
    writer(layout, stlink_serial, package_file)
    return waiter(device, package.checksum, run=info_command)
