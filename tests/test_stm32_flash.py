import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path

from app.service.model_flash import BTF_HEADER_FORMAT, ModelFlashError
from app.service.stm32_flash import (
    LAYOUTS,
    MLP_HEADER_FORMAT,
    deploy_stm32_model,
    fnv1a32,
    parse_for_board,
    parse_mlp_package,
    write_stm32_model,
)

MODELS = Path(__file__).resolve().parent.parent / "models"
STLINK = "066FFF575285514867145826"


def _btf(body_bytes: int = 100) -> bytes:
    total = 64 + body_bytes
    rest = struct.pack("<32sBBHIfI", b"tiny\0", 0, 0, 0, 0, 0.0, 0) + b"\x01" * body_bytes
    return struct.pack("<4sHHII", b"BTF1", 1, 64, total, zlib.crc32(rest) & 0xFFFFFFFF) + rest


def _mlp() -> bytes:
    sizes = (64 * 16, 16 * 4, 16 * 10, 10 * 4)
    payload = b"\x02" * sum(sizes)
    header = struct.pack(MLP_HEADER_FORMAT, b"MLP1", 1, 64, 16, 10, 0, 1.0, 1.0, 1.0, 1.0, *sizes, fnv1a32(payload))
    return header + payload


def _info(board_id: str, firmware: str = "tflm_runtime", checksum: str | None = None) -> dict:
    model = {"loaded": checksum is not None, "checksum": checksum}
    return {"type": "info", "firmware_id": firmware, "board": {"board_id": board_id}, "model": model}


class PackageForBoardTests(unittest.TestCase):
    def test_header_format_matches_the_esp32_one(self):
        self.assertEqual(struct.calcsize(BTF_HEADER_FORMAT), 64)
        self.assertEqual(struct.calcsize(MLP_HEADER_FORMAT), 52)

    def test_catalog_mlp_model_is_valid_and_has_the_checksum_the_board_reports(self):
        package = parse_mlp_package((MODELS / "mlp" / "default_model.bin").read_bytes())
        self.assertEqual(package.firmware, "mlp")
        self.assertEqual(package.checksum, 0x12550A83)

    def test_broken_mlp_model_is_rejected(self):
        data = bytearray(_mlp())
        data[-1] ^= 0xFF
        with self.assertRaises(ModelFlashError) as caught:
            parse_mlp_package(bytes(data))
        self.assertEqual(caught.exception.code, "invalid_package")

    def test_tflm_board_takes_btf1(self):
        package = parse_for_board(_btf(), "nucleo_f446re", LAYOUTS["nucleo_f446re"])
        self.assertEqual(package.firmware, "tflm_runtime")

    def test_tflm_board_refuses_mlp1(self):
        with self.assertRaises(ModelFlashError) as caught:
            parse_for_board(_mlp(), "nucleo_f446re", LAYOUTS["nucleo_f446re"])
        self.assertEqual(caught.exception.code, "unsupported_format")

    def test_small_board_refuses_btf1(self):
        with self.assertRaises(ModelFlashError) as caught:
            parse_for_board(_btf(), "nucleo_f103rb", LAYOUTS["nucleo_f103rb"])
        self.assertEqual(caught.exception.code, "unsupported_format")

    def test_model_larger_than_this_boards_region_is_oversize(self):
        with self.assertRaises(ModelFlashError) as caught:
            parse_for_board(_btf(300_000), "nucleo_f446re", LAYOUTS["nucleo_f446re"])
        self.assertEqual(caught.exception.code, "oversize")
        parse_for_board(_btf(300_000), "nucleo_l476rg", LAYOUTS["nucleo_l476rg"])

    def test_every_region_starts_in_flash_and_is_not_the_firmware_start(self):
        for board_id, layout in LAYOUTS.items():
            self.assertGreater(layout.model_start, 0x08000000, board_id)
            self.assertGreater(layout.model_bytes, 0, board_id)


class WriteTests(unittest.TestCase):
    def _write(self, output: str, returncode: int = 0, serial: str = STLINK) -> list[str]:
        seen: list[str] = []

        def runner(command, **_):
            seen.extend(command)
            return subprocess.CompletedProcess(command, returncode, "", output)

        import os
        from unittest.mock import patch

        with patch.dict(os.environ, {"OPENOCD_BIN": "openocd"}):
            write_stm32_model(LAYOUTS["stm32f469i_disco"], serial, Path("/tmp/model.bin"), runner)
        return seen

    def test_writes_to_the_model_region_of_the_named_stlink(self):
        command = self._write("** Programming Finished **\n** Verified OK **\n** Resetting Target **")
        self.assertIn(f"adapter serial {STLINK}", command)
        self.assertIn("target/stm32f4x.cfg", command)
        self.assertIn("0x08080000 verify reset exit", command[-1])

    def test_debug_servers_are_off_so_two_boards_can_be_written_at_once(self):
        # Regression: 두 번째 openocd 가 gdb 포트(3333)를 못 잡아 Error 를 내고 FLASH_FAILED 가 됐다 (2026-12-06 실기)
        command = self._write("** Verified OK **")
        for port in ("gdb_port disabled", "tcl_port disabled", "telnet_port disabled"):
            self.assertIn(port, command)
            self.assertLess(command.index(port), command.index("target/stm32f4x.cfg"))

    def test_never_writes_without_a_stlink_serial(self):
        with self.assertRaises(ModelFlashError) as caught:
            self._write("** Verified OK **", serial="")
        self.assertEqual(caught.exception.code, "flash_failed")

    def test_openocd_error_is_a_flash_failure(self):
        for output, code in (("Error: init mode failed", 1), ("Error: flash write failed", 0), ("no verify line", 0)):
            with self.assertRaises(ModelFlashError) as caught:
                self._write(output, code)
            self.assertEqual(caught.exception.code, "flash_failed")

    def test_harmless_libusb_line_is_not_a_failure(self):
        self._write("Error: libusb_open() failed with LIBUSB_ERROR_ACCESS\n** Verified OK **")


class DeployTests(unittest.TestCase):
    def _deploy(self, data: bytes, info: dict):
        written: list = []
        with tempfile.TemporaryDirectory() as raw:
            package = Path(raw) / "model.bin"
            package.write_bytes(data)
            result = deploy_stm32_model(
                Path("dev"),
                package,
                STLINK,
                info_command=lambda device, command: info,
                writer=lambda layout, serial, path: written.append((layout, serial)),
                waiter=lambda device, checksum, run: {"type": "info", "booted": checksum},
            )
        return result, written

    def test_writes_then_waits_for_the_same_checksum(self):
        data = _btf()
        result, written = self._deploy(data, _info("stm32f469i_disco"))
        self.assertEqual(written, [(LAYOUTS["stm32f469i_disco"], STLINK)])
        self.assertEqual(result["booted"], struct.unpack_from("<I", data, 12)[0])

    def test_same_model_is_not_written_again(self):
        data = _btf()
        checksum = f"0x{struct.unpack_from('<I', data, 12)[0]:08x}"
        result, written = self._deploy(data, _info("stm32f469i_disco", checksum=checksum))
        self.assertEqual(written, [])
        self.assertEqual(result["model"]["checksum"], checksum)

    def test_unknown_board_is_not_written(self):
        with self.assertRaises(ModelFlashError) as caught:
            self._deploy(_btf(), _info("some_new_board"))
        self.assertEqual(caught.exception.code, "board_not_supported")

    def test_bridge_board_is_not_written_through_the_bridge_stlink(self):
        with self.assertRaises(ModelFlashError) as caught:
            self._deploy(_btf(), _info("f4xx_f407ve"))
        self.assertEqual(caught.exception.code, "board_not_supported")

    def test_mlp_model_goes_to_the_mlp_board(self):
        _, written = self._deploy(_mlp(), _info("nucleo_f103rb", firmware="mlp"))
        self.assertEqual(written[0][0].model_start, 0x0801C000)

    def test_firmware_of_another_kind_is_a_mismatch(self):
        with self.assertRaises(ModelFlashError) as caught:
            self._deploy(_btf(), _info("stm32f469i_disco", firmware="something_else"))
        self.assertEqual(caught.exception.code, "firmware_mismatch")


if __name__ == "__main__":
    unittest.main()
