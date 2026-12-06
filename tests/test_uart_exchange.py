import unittest
from contextlib import ExitStack
from pathlib import Path
from typing import get_args
from unittest.mock import patch

from app.board import BoardFailure, BoardJob
from app.board.esp32 import Esp32Board
from app.schema.messages import ExceptionCode
from app.service.uart_exchange import (
    UartBoardError,
    run_uart_command,
    uart_command_from_exec,
    uart_message_to_report_payload,
)


class UartExecTests(unittest.TestCase):
    def test_demo_exec_parses_command(self):
        self.assertEqual(uart_command_from_exec({"kind": "esp32Uart", "command": "i"}), "i")
        self.assertIsNone(uart_command_from_exec({"kind": "code"}))
        self.assertIsNone(uart_command_from_exec({"kind": "esp32Uart", "command": "z"}))

    def test_eval_maps_to_report_metrics(self):
        payload = uart_message_to_report_payload(
            {"type": "eval", "accuracy": 0.9, "avg_us": 100_000.0}
        )
        self.assertAlmostEqual(payload["errorRate"], 10.0)
        self.assertAlmostEqual(payload["fps"], 10.0)


def _serial(lines: bytes):
    """실제 포트 없이 run_uart_command 를 돌린다. 보드가 lines 를 한 번에 보낸 것처럼 읽힌다."""
    chunks = [lines]

    def read(_fd, _size):
        return chunks.pop(0) if chunks else b""

    return (
        patch("app.service.uart_exchange.os.open", return_value=1),
        patch("app.service.uart_exchange.os.read", side_effect=read),
        patch("app.service.uart_exchange.os.write"),
        patch("app.service.uart_exchange.select.select", return_value=([1], [], [])),
        patch("app.service.uart_exchange.os.close"),
        patch("app.service.uart_exchange.termios.tcgetattr", return_value=[0, 0, 0, 0, 0, 0, [0] * 32]),
        patch("app.service.uart_exchange.termios.tcsetattr"),
        patch("app.service.uart_exchange.termios.tcflush"),
    )


class RunUartCommandTests(unittest.TestCase):
    def _run(self, command: str, lines: bytes) -> dict:
        with ExitStack() as stack:
            for item in _serial(lines):
                stack.enter_context(item)
            return run_uart_command(Path("/dev/null"), command)

    def test_reads_expected_json_line(self):
        self.assertEqual(self._run("m", b'{"type":"info","proto":2}\n')["type"], "info")

    def test_skips_boot_noise_and_periodic_metrics(self):
        body = self._run("b", b'ets Jul 29 2019\r\n{"type":"metrics","seq":3,"fps":1.0}\r\n{"type":"bench","fps":12.5}\r\n')
        self.assertEqual(body, {"type": "bench", "fps": 12.5})

    def test_labels_command_returns_the_label_list(self):
        body = self._run("l", b'{"type":"labels","count":2,"labels":["yes","no"],"shown":2,"truncated":false}\r\n')
        self.assertEqual(body["labels"], ["yes", "no"])

    def test_periodic_command_returns_the_new_state(self):
        body = self._run("p", b'{"type":"periodic","enabled":false,"interval_ms":5000}\r\n')
        self.assertEqual(body, {"type": "periodic", "enabled": False, "interval_ms": 5000})

    def test_board_refusal_is_raised_at_once_with_its_code(self):
        line = b'{"type":"error","code":"no_eval_samples","message":"package has no eval samples"}\r\n'
        with self.assertRaises(UartBoardError) as caught:
            self._run("a", line)
        self.assertEqual(caught.exception.code, "no_eval_samples")
        self.assertIn("package has no eval samples", str(caught.exception))

    def test_port_that_is_not_a_serial_device_is_a_uart_failure(self):
        import tempfile

        from app.service.uart_exchange import UartCommandError

        with tempfile.NamedTemporaryFile() as plain_file:
            with self.assertRaises(UartCommandError) as caught:
                run_uart_command(Path(plain_file.name), "m")
        self.assertIn("시리얼 포트로 설정하지 못했습니다", str(caught.exception))

    def test_noise_byte_refusal_does_not_hide_the_real_answer(self):
        lines = (
            b'{"type":"error","code":"unknown_command","message":"got \'n\' (0x6E); use i, b, m, p, a or l"}\r\n'
            b'{"type":"info","proto":2}\r\n'
        )
        self.assertEqual(self._run("m", lines)["type"], "info")

    def test_refusal_of_our_own_letter_is_raised_at_once(self):
        line = b'{"type":"error","code":"unknown_command","message":"got \'a\' (0x61); use i, b, m or p"}\r\n'
        with self.assertRaises(UartBoardError) as caught:
            self._run("a", line)
        self.assertEqual(caught.exception.code, "unknown_command")

    def test_busy_port_on_write_is_retried(self):
        # Regression: 비블로킹 포트에 명령을 쓰는 순간 EAGAIN 이 나면 BOARD_SILENT 로 배포가 실패했다 (2026-12-06 ESP32 세션 22)
        busy = BlockingIOError(11, "Resource temporarily unavailable")
        with ExitStack() as stack:
            for item in _serial(b'{"type":"info","proto":2}\n'):
                stack.enter_context(item)
            write = stack.enter_context(patch("app.service.uart_exchange.os.write", side_effect=[busy, busy, 1]))
            body = run_uart_command(Path("/dev/null"), "m")
        self.assertEqual(body["type"], "info")
        self.assertEqual(write.call_count, 3)

    def test_port_that_never_takes_the_command_is_a_uart_failure(self):
        from app.service.uart_exchange import UartCommandError

        busy = BlockingIOError(11, "Resource temporarily unavailable")
        with ExitStack() as stack:
            for item in _serial(b""):
                stack.enter_context(item)
            stack.enter_context(patch("app.service.uart_exchange.os.write", side_effect=busy))
            stack.enter_context(patch("app.service.uart_exchange.time.sleep"))
            with self.assertRaises(UartCommandError) as caught:
                run_uart_command(Path("/dev/null"), "m")
        self.assertIn("명령을 쓰지 못했습니다", str(caught.exception))

    def test_boot_time_error_is_not_taken_as_the_answer(self):
        lines = b'{"type":"error","code":"unsupported_op","message":"op 12"}\r\n{"type":"info","proto":2}\r\n'
        self.assertEqual(self._run("m", lines)["type"], "info")


class BoardRefusalCodeTests(unittest.TestCase):
    def _code(self, board_code: str) -> str:
        job = BoardJob(Path("dev"), "sha", 0, {"kind": "esp32Uart", "command": "a"}, Path("unused"), "slot")
        with patch("app.board.esp32.run_uart_command", side_effect=UartBoardError(board_code, "why")):
            with self.assertRaises(BoardFailure) as caught:
                Esp32Board().deliver(job)
        self.assertIn("why", caught.exception.message)
        return caught.exception.code

    def test_known_refusals_get_their_own_code(self):
        self.assertEqual(self._code("model_not_loaded"), "MODEL_NOT_LOADED")
        self.assertEqual(self._code("no_eval_samples"), "NO_EVAL_SAMPLES")
        self.assertEqual(self._code("invoke_failed"), "INVOKE_FAILED")

    def test_other_refusals_are_uart_failed(self):
        self.assertEqual(self._code("some_future_code"), "UART_FAILED")

    def test_every_refusal_code_is_in_the_contract(self):
        known = set(get_args(ExceptionCode))
        for code in ("model_not_loaded", "no_eval_samples", "invoke_failed", "some_future_code"):
            self.assertIn(self._code(code), known)


if __name__ == "__main__":
    unittest.main()
