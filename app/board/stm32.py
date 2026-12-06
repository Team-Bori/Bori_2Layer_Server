from pathlib import Path

from app.board.final_board import register
from app.board.uart_runtime import UartRuntimeBoard
from app.core.usb_scan import serial_from_slot_name
from app.service.stm32_flash import LAYOUTS, deploy_stm32_model
from app.service.uart_exchange import UartBoardError, UartCommandError, run_uart_command


class Stm32Board(UartRuntimeBoard):
    """ST-LINK 가 달린 STM32 보드. 기종(칩, 모델 칸 위치)은 보드가 m 으로 알려 준 board_id 로 정한다."""

    kind = "stm32"

    @classmethod
    def matches(cls, usb_slot: str) -> bool:
        name = usb_slot.lower()
        return "stmicroelectronics" in name or "stlink" in name

    def _exchange(self, device: Path, command: str) -> dict:
        try:
            return run_uart_command(device, command)
        except UartBoardError:
            raise
        except (UartCommandError, OSError):
            # 포트가 잠깐 바쁘다고 하는 경우(EAGAIN)도 같은 원인이다.
            # 쉬다가 포트를 처음 열면 ST-LINK 에 쌓인 로그 때문에 첫 답이 깨진다. 다시 보내면 온다. (2026-12-01 실기)
            if command == "p":
                # p 는 켜기/끄기를 뒤집어서 두 번 보내면 원래대로 돌아간다
                raise
            return run_uart_command(device, command)

    def _model_region_bytes(self, board_id: str | None, info: dict) -> int | None:
        layout = LAYOUTS.get(board_id or "")
        return layout.model_bytes if layout else None

    def _write_model(self, device: Path, package: Path) -> dict:
        # by-id 이름의 시리얼이 곧 그 보드에 달린 ST-LINK 의 시리얼이다
        return deploy_stm32_model(
            device, package, serial_from_slot_name(device.name), info_command=self._exchange
        )


register(Stm32Board)
