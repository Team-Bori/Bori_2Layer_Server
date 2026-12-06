import unittest
from pathlib import Path
from unittest.mock import patch

from app.board import BoardFailure, BoardJob, board_for
from app.board.stm32 import Stm32Board
from app.service.model_flash import ModelFlashError
from app.service.uart_exchange import UartBoardError, UartCommandError

SLOT = "usb-STMicroelectronics_STM32_STLink_066FFF535154887767101949-if02"


def _job(exec_info: dict) -> BoardJob:
    return BoardJob(Path("dev"), "sha", 0, exec_info, Path("unused"), SLOT)


class Stm32BoardTests(unittest.TestCase):
    def test_stlink_slot_uses_stm32(self):
        self.assertIsInstance(board_for(SLOT), Stm32Board)

    def test_uart_command_becomes_a_report_payload(self):
        body = {"type": "bench", "fps": 4233.288}
        with patch("app.board.stm32.run_uart_command", return_value=body):
            payload = Stm32Board().deliver(_job({"kind": "esp32Uart", "command": "b"}))
        self.assertEqual(payload["fps"], 4233.288)
        self.assertEqual(payload["uart"], body)

    def test_first_garbled_answer_is_asked_again(self):
        answers = [UartCommandError("m: info 응답이 오지 않았습니다."), {"type": "info", "proto": 1}]
        with patch("app.board.stm32.run_uart_command", side_effect=answers) as run:
            payload = Stm32Board().deliver(_job({"kind": "esp32Uart", "command": "m"}))
        self.assertEqual(run.call_count, 2)
        self.assertEqual(payload["uart"]["type"], "info")

    def test_busy_port_is_asked_again(self):
        answers = [BlockingIOError(11, "Resource temporarily unavailable"), {"type": "info", "proto": 1}]
        with patch("app.board.stm32.run_uart_command", side_effect=answers) as run:
            Stm32Board().deliver(_job({"kind": "esp32Uart", "command": "m"}))
        self.assertEqual(run.call_count, 2)

    def test_periodic_toggle_is_not_sent_twice(self):
        with patch("app.board.stm32.run_uart_command", side_effect=UartCommandError("p")) as run:
            with self.assertRaises(BoardFailure) as caught:
                Stm32Board().deliver(_job({"kind": "esp32Uart", "command": "p"}))
        self.assertEqual(run.call_count, 1)
        self.assertEqual(caught.exception.code, "UART_FAILED")

    def test_command_the_firmware_lacks_fails_without_retry(self):
        refusal = UartBoardError("unknown_command", "got 'a' (0x61); use i, b, m or p")
        with patch("app.board.stm32.run_uart_command", side_effect=refusal) as run:
            with self.assertRaises(BoardFailure) as caught:
                Stm32Board().deliver(_job({"kind": "esp32Uart", "command": "a"}))
        self.assertEqual(run.call_count, 1)
        self.assertEqual(caught.exception.code, "UART_FAILED")
        self.assertIn("got 'a'", caught.exception.message)

    def test_model_placement_goes_to_the_stlink_of_this_slot(self):
        info = {"type": "info", "firmware_id": "tflm_runtime"}
        with patch("app.board.stm32.deploy_stm32_model", return_value=info) as deploy:
            payload = Stm32Board().deliver(
                BoardJob(Path("/dev/serial/by-id") / SLOT, "sha", 0, {"kind": "esp32Model"}, Path("pkg.bin"), SLOT)
            )
        self.assertEqual(deploy.call_args.args[2], "066FFF535154887767101949")
        self.assertEqual(payload["uart"], info)

    def test_flash_failure_becomes_a_coded_board_failure(self):
        error = ModelFlashError("board_not_supported", "모르는 보드")
        with patch("app.board.stm32.deploy_stm32_model", side_effect=error):
            with self.assertRaises(BoardFailure) as caught:
                Stm32Board().deliver(_job({"kind": "esp32Model"}))
        self.assertEqual(caught.exception.code, "BOARD_NOT_SUPPORTED")

    def test_firmware_without_accuracy_command_gives_no_accuracy(self):
        refusal = UartBoardError("unknown_command", "got 'a' (0x61); use i, b, m or p")
        with patch("app.board.stm32.run_uart_command", side_effect=refusal):
            self.assertIsNone(Stm32Board().evaluate(Path("dev")))

    def test_specs_come_from_the_boards_own_answer(self):
        info = {"type": "info", "firmware_id": "mlp", "board": {"board_id": "nucleo_f103rb", "chip": "STM32F103RB"},
                "model": {"partition_bytes": 16384}}
        with patch("app.board.stm32.run_uart_command", return_value=info):
            spec = Stm32Board().describe(Path("dev"))
        self.assertEqual(spec, {"boardId": "nucleo_f103rb", "chip": "STM32F103RB", "firmwareId": "mlp",
                                "modelFormat": "MLP1", "modelRegionBytes": 16384})

    def test_missing_region_size_falls_back_to_the_layout_table(self):
        info = {"type": "info", "firmware_id": "tflm_runtime", "board": {"board_id": "nucleo_f446re"}}
        with patch("app.board.stm32.run_uart_command", return_value=info):
            spec = Stm32Board().describe(Path("dev"))
        self.assertEqual((spec["modelFormat"], spec["modelRegionBytes"]), ("BTF1", 262144))

    def test_silent_board_has_no_specs(self):
        with patch("app.board.stm32.run_uart_command", side_effect=UartCommandError("m")):
            self.assertIsNone(Stm32Board().describe(Path("dev")))

    def test_sample_of_mlp_firmware_shows_the_prediction(self):
        body = {"type": "inference", "pred": 5, "latency_us": 240, "memory": {"heap_total": 15352, "heap_free": 14088}}
        with patch("app.board.stm32.run_uart_command", return_value=body):
            sample = Stm32Board().sample(Path("dev"))
        self.assertEqual(sample["latencyMs"], 0.24)
        self.assertEqual(sample["memPct"], 8.23)
        self.assertIn("pred 5", sample["line"])


if __name__ == "__main__":
    unittest.main()
