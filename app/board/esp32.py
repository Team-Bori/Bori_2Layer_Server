from pathlib import Path

from app.board.final_board import register
from app.board.uart_runtime import UartRuntimeBoard
from app.service.model_flash import MODEL_PARTITION_BYTES, deploy_model
from app.service.uart_exchange import run_uart_command


class Esp32Board(UartRuntimeBoard):
    """BTF1 패키지를 0x200000 모델 칸에 esptool 로 쓴다. 체크섬이 같으면 쓰지 않는다."""

    kind = "esp32"
    default_board_id = "esp32"

    @classmethod
    def matches(cls, usb_slot: str) -> bool:
        name = usb_slot.lower()
        if "espressif" in name or "esp32" in name:
            return True
        # 시연: QinHeng CH9102 USB-serial (Espressif JTAG 이름이 아님)
        return "1a86" in name and "single_serial" in name

    def _exchange(self, device: Path, command: str) -> dict:
        return run_uart_command(device, command)

    def _model_region_bytes(self, board_id: str | None, info: dict) -> int | None:
        return MODEL_PARTITION_BYTES

    def _write_model(self, device: Path, package: Path) -> dict:
        return deploy_model(device, package)


register(Esp32Board)
