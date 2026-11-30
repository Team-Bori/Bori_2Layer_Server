import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import get_args
from unittest.mock import patch

from app.board import BoardFailure, BoardJob
from app.board.esp32 import Esp32Board
from app.schema.messages import ExceptionCode
from app.service import model_flash
from app.service.model_flash import (
    ModelFlashError,
    deploy_model,
    loaded_checksum,
    parse_package,
    wait_for_model,
    write_model,
)
from app.service.uart_exchange import UartCommandError

MODELS = Path(__file__).resolve().parent.parent / "models"
KWS = MODELS / "mlperf_kws_dscnn_int8" / "default_model.bin"


def _info(checksum: str | None, *, firmware: str = "tflm_runtime", loaded: bool = True) -> dict:
    body: dict = {"type": "info", "firmware_id": firmware}
    if checksum is not None:
        body["model"] = {"loaded": loaded, "id": "x", "checksum": checksum}
    return body


class ParsePackageTests(unittest.TestCase):
    def test_every_btf1_model_in_the_catalog_parses_with_the_catalog_checksum(self):
        catalog = json.loads((MODELS / "catalog.json").read_text())["models"]
        checked = 0
        for entry in catalog:
            if entry["package_format"] != "BTF1":
                continue
            data = (MODELS / entry["model_id"] / "default_model.bin").read_bytes()
            package = parse_package(data)
            self.assertEqual(package.model_id, entry["model_id"])
            self.assertEqual(f"0x{package.checksum:08x}", entry["package"]["checksum"])
            self.assertEqual(package.size, entry["package"]["size_bytes"])
            checked += 1
        self.assertEqual(checked, 7)

    def test_mlp1_is_refused_because_the_board_runs_tflm(self):
        with self.assertRaises(ModelFlashError) as caught:
            parse_package((MODELS / "mlp" / "default_model.bin").read_bytes())
        self.assertEqual(caught.exception.code, "unsupported_format")

    def test_not_a_package(self):
        with self.assertRaises(ModelFlashError) as caught:
            parse_package(b"hello world" * 10)
        self.assertEqual(caught.exception.code, "invalid_package")

    def test_common_wrong_uploads_are_named(self):
        tflite = b"\x1c\x00\x00\x00TFL3" + b"\0" * 64
        cases = {
            "LFS": b"version https://git-lfs.github.com/spec/v1\noid sha256:abc\nsize 169216\n",
            "HTML": b"\n<!DOCTYPE html><html><head><title>GitHub</title>",
            "tflite": tflite,
        }
        for needle, data in cases.items():
            with self.subTest(needle):
                with self.assertRaises(ModelFlashError) as caught:
                    parse_package(data)
                self.assertEqual(caught.exception.code, "invalid_package")
                self.assertIn(needle, caught.exception.message)

    def test_flipped_byte_fails_crc(self):
        data = bytearray(KWS.read_bytes())
        data[200] ^= 0xFF
        with self.assertRaises(ModelFlashError) as caught:
            parse_package(bytes(data))
        self.assertEqual(caught.exception.code, "invalid_package")
        self.assertIn("crc32", caught.exception.message)

    def test_truncated_file_fails(self):
        with self.assertRaises(ModelFlashError):
            parse_package(KWS.read_bytes()[:-10])

    def test_extra_bytes_after_the_package_fail(self):
        with self.assertRaises(ModelFlashError):
            parse_package(KWS.read_bytes() + b"\0")


class LoadedChecksumTests(unittest.TestCase):
    def test_reads_hex_checksum(self):
        self.assertEqual(loaded_checksum(_info("0x11ada3cc")), 0x11ADA3CC)

    def test_no_model_or_not_loaded(self):
        self.assertIsNone(loaded_checksum(_info(None)))
        self.assertIsNone(loaded_checksum(_info("0x11ada3cc", loaded=False)))
        self.assertIsNone(loaded_checksum(_info("zzz")))


class WriteModelTests(unittest.TestCase):
    def test_runs_the_same_esptool_command_as_the_flash_script(self):
        calls = []

        def runner(command, **kwargs):
            calls.append((command, kwargs))
            return subprocess.CompletedProcess(command, 0, "", "")

        with patch.object(model_flash, "find_esptool", return_value=["esptool"]):
            write_model(Path("/dev/serial/by-id/x"), Path("/tmp/m.bin"), runner=runner)
        command, kwargs = calls[0]
        self.assertEqual(
            command,
            [
                "esptool", "--chip", "esp32", "-p", "/dev/serial/by-id/x", "-b", "921600",
                "write_flash", "--flash_mode", "dio", "--flash_size", "detect", "0x200000", "/tmp/m.bin",
            ],
        )
        self.assertEqual(kwargs["timeout"], model_flash.FLASH_TIMEOUT_SECONDS)

    def test_nonzero_exit_reports_the_tail(self):
        def runner(command, **kwargs):
            return subprocess.CompletedProcess(command, 2, "", "line1\nline2\nFailed to connect")

        with patch.object(model_flash, "find_esptool", return_value=["esptool"]):
            with self.assertRaises(ModelFlashError) as caught:
                write_model(Path("d"), Path("f"), runner=runner)
        self.assertEqual(caught.exception.code, "flash_failed")
        self.assertIn("Failed to connect", caught.exception.message)

    def test_timeout(self):
        def runner(command, **kwargs):
            raise subprocess.TimeoutExpired(command, 1)

        with patch.object(model_flash, "find_esptool", return_value=["esptool"]):
            with self.assertRaises(ModelFlashError) as caught:
                write_model(Path("d"), Path("f"), runner=runner)
        self.assertEqual(caught.exception.code, "flash_timeout")

    def test_esptool_override_from_environment(self):
        with patch.dict("os.environ", {"ESPTOOL_BIN": "/opt/py/bin/python -m esptool"}):
            self.assertEqual(model_flash.find_esptool(), ["/opt/py/bin/python", "-m", "esptool"])


class WaitForModelTests(unittest.TestCase):
    def _clock(self):
        state = {"now": 0.0}

        def clock():
            return state["now"]

        def sleep(seconds):
            state["now"] += seconds

        return clock, sleep

    def test_retries_until_the_new_model_answers(self):
        clock, sleep = self._clock()
        answers = iter([UartCommandError("booting"), _info("0x00000001"), _info("0x0000abcd")])

        def run(device, command):
            answer = next(answers)
            if isinstance(answer, Exception):
                raise answer
            return answer

        info = wait_for_model(Path("d"), 0xABCD, run=run, sleep=sleep, clock=clock, settle=3, timeout=20)
        self.assertEqual(loaded_checksum(info), 0xABCD)

    def test_board_that_cannot_load_the_model_fails_at_once(self):
        clock, sleep = self._clock()
        calls = []
        rejected = {"type": "info", "model": {"loaded": False, "load_error": "unsupported_op"}}

        def run(device, command):
            calls.append(command)
            return rejected

        with self.assertRaises(ModelFlashError) as caught:
            wait_for_model(Path("d"), 1, run=run, sleep=sleep, clock=clock, settle=3, timeout=20)
        self.assertEqual(caught.exception.code, "model_load_failed")
        self.assertIn("unsupported_op", caught.exception.message)
        self.assertEqual(len(calls), 1)

    def test_gives_up_after_the_timeout(self):
        clock, sleep = self._clock()

        def run(device, command):
            raise UartCommandError("silent")

        with self.assertRaises(ModelFlashError) as caught:
            wait_for_model(Path("d"), 1, run=run, sleep=sleep, clock=clock, settle=3, timeout=5)
        self.assertEqual(caught.exception.code, "boot_check_failed")


class DeployModelTests(unittest.TestCase):
    def setUp(self):
        self.raw = tempfile.TemporaryDirectory()
        self.addCleanup(self.raw.cleanup)
        self.file = Path(self.raw.name) / "artifact"
        self.file.write_bytes(KWS.read_bytes())
        self.checksum = parse_package(KWS.read_bytes()).checksum
        self.written: list[Path] = []

    def _deploy(self, board_info, waiter=None):
        return deploy_model(
            Path("dev"),
            self.file,
            info_command=lambda device, command: board_info,
            writer=lambda device, file: self.written.append(file),
            waiter=waiter or (lambda device, checksum: _info(f"0x{checksum:08x}")),
        )

    def test_same_checksum_is_not_written_again(self):
        info = self._deploy(_info(f"0x{self.checksum:08x}"))
        self.assertEqual(self.written, [])
        self.assertEqual(loaded_checksum(info), self.checksum)

    def test_different_model_is_written_then_verified(self):
        info = self._deploy(_info("0x00000001"))
        self.assertEqual(self.written, [self.file])
        self.assertEqual(loaded_checksum(info), self.checksum)

    def test_board_without_a_model_gets_one(self):
        self._deploy(_info(None))
        self.assertEqual(self.written, [self.file])

    def test_wrong_firmware_is_refused_before_writing(self):
        with self.assertRaises(ModelFlashError) as caught:
            self._deploy(_info("0x00000001", firmware="mlp"))
        self.assertEqual(caught.exception.code, "firmware_mismatch")
        self.assertEqual(self.written, [])

    def test_invalid_package_is_refused_before_touching_the_board(self):
        self.file.write_bytes(b"not a package")
        with self.assertRaises(ModelFlashError) as caught:
            deploy_model(
                Path("dev"),
                self.file,
                info_command=lambda device, command: self.fail("보드를 건드리면 안 된다"),
            )
        self.assertEqual(caught.exception.code, "invalid_package")

    def test_silent_board(self):
        def silent(device, command):
            raise UartCommandError("no answer")

        with self.assertRaises(ModelFlashError) as caught:
            deploy_model(Path("dev"), self.file, info_command=silent)
        self.assertEqual(caught.exception.code, "board_silent")


class Esp32PlaceModelTests(unittest.TestCase):
    def setUp(self):
        self.raw = tempfile.TemporaryDirectory()
        self.addCleanup(self.raw.cleanup)
        self.file = Path(self.raw.name) / "artifact"
        self.file.write_bytes(b"not a package")

    def _job(self, exec_info):
        return BoardJob(Path("dev"), "sha", 13, exec_info, self.file, "slot-1")

    def test_failure_is_raised_with_an_exception_code(self):
        with self.assertRaises(BoardFailure) as caught:
            Esp32Board().deliver(self._job({"kind": "esp32Model"}))
        self.assertEqual(caught.exception.code, "INVALID_PACKAGE")
        self.assertTrue(caught.exception.message)

    def test_every_flash_code_is_a_known_exception_code(self):
        known = set(get_args(ExceptionCode))
        for code in (
            "invalid_package",
            "unsupported_format",
            "oversize",
            "firmware_mismatch",
            "board_silent",
            "esptool_missing",
            "flash_failed",
            "flash_timeout",
            "boot_check_failed",
            "model_load_failed",
        ):
            with patch("app.board.esp32.deploy_model", side_effect=ModelFlashError(code, "x")):
                with self.assertRaises(BoardFailure) as caught:
                    Esp32Board().deliver(self._job({"kind": "esp32Model"}))
            self.assertIn(caught.exception.code, known)

    def test_model_partition_overflow_is_not_the_artifact_oversize(self):
        with patch("app.board.esp32.deploy_model", side_effect=ModelFlashError("oversize", "x")):
            with self.assertRaises(BoardFailure) as caught:
                Esp32Board().deliver(self._job({"kind": "esp32Model"}))
        self.assertEqual(caught.exception.code, "MODEL_OVERSIZE")

    def test_success_returns_the_board_info(self):
        info = _info("0x00000001")
        with patch("app.board.esp32.deploy_model", return_value=info):
            report = Esp32Board().deliver(self._job({"kind": "esp32Model"}))
        self.assertEqual(report["uart"], info)

    def test_uart_failure_is_raised_instead_of_swallowed(self):
        with patch("app.board.esp32.run_uart_command", side_effect=UartCommandError("silent")):
            with self.assertRaises(BoardFailure) as caught:
                Esp32Board().deliver(self._job({"kind": "esp32Uart", "command": "i"}))
        self.assertEqual(caught.exception.code, "UART_FAILED")


if __name__ == "__main__":
    unittest.main()
