import unittest
from pathlib import Path

from app.board import BoardFailure, BoardJob, BoardNotReady, board_for, register, unregister
from app.board.esp32 import Esp32Board
from app.board.final_board import FinalBoard
from app.board.raspberry_pi3 import RaspberryPi3Board
from app.board.unspecified import UnspecifiedBoard


class _TinyBoard(FinalBoard):
    kind = "tiny"

    @classmethod
    def matches(cls, usb_slot: str) -> bool:
        return usb_slot.startswith("tiny-")

    def deliver(self, job: BoardJob) -> None:
        job.device.write_bytes(b"tiny")


class BoardSelectionTests(unittest.TestCase):
    def test_esp32_slot_uses_esp32(self):
        board = board_for("usb-Espressif_USB_JTAG_serial_ABC-if00")
        self.assertIsInstance(board, Esp32Board)

    def test_name_containing_esp32_uses_esp32(self):
        board = board_for("usb-esp32_AABB-if00")
        self.assertIsInstance(board, Esp32Board)

    def test_ch9102_serial_adapter_uses_esp32_demo(self):
        board = board_for("usb-1a86_USB_Single_Serial_5CD2000899-if00")
        self.assertIsInstance(board, Esp32Board)

    def test_raspberry_pi3_slot(self):
        board = board_for("usb-Raspberry_Pi_3-if00")
        self.assertIsInstance(board, RaspberryPi3Board)

    def test_rpi3_slot(self):
        board = board_for("usb-rpi3_AABB-if00")
        self.assertIsInstance(board, RaspberryPi3Board)

    def test_unknown_slot_keeps_header_write(self):
        board = board_for("usb-FTDI_FT232R_A1B2-if00")
        self.assertIsInstance(board, UnspecifiedBoard)

    def test_new_board_is_selected_after_register(self):
        register(_TinyBoard)
        try:
            board = board_for("tiny-1")
            self.assertIsInstance(board, _TinyBoard)
        finally:
            unregister(_TinyBoard)
        self.assertIsInstance(board_for("tiny-1"), UnspecifiedBoard)


class BoardDeliverTests(unittest.TestCase):
    def test_esp32_does_not_use_the_generic_header_write(self):
        import tempfile

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            device = root / "port"
            device.write_bytes(b"")
            artifact = root / "artifact"
            artifact.write_bytes(b"zip")
            with self.assertRaises(BoardFailure) as caught:
                Esp32Board().deliver(BoardJob(device, "abc", 3, {"kind": "code"}, artifact, "slot"))
            self.assertEqual(caught.exception.code, "INVALID_PACKAGE")
            self.assertEqual(device.read_bytes(), b"")

    def test_esp32_invoke_encodes_without_opening_a_port(self):
        self.assertEqual(Esp32Board().invoke("i"), b"i")

    def test_esp32_read_reports_decodes_uart_lines(self):
        import tempfile

        from app.service.report import ReportReader

        with tempfile.TemporaryDirectory() as raw:
            device = Path(raw) / "port"
            device.write_bytes(b"")
            reader = ReportReader()
            board = Esp32Board()
            self.assertEqual(board.read_reports(reader, "esp32", device), [])
            with device.open("ab") as port:
                port.write(b'ets Jul 29 2019\n{"type":"info","proto":2}\n{"type":"metrics","fps":1}\n')
            reports = board.read_reports(reader, "esp32", device)
            self.assertEqual(len(reports), 1)
            self.assertEqual(reports[0]["uart"], {"type": "info", "proto": 2})

    def test_raspberry_pi3_stops_before_the_generic_write(self):
        device = Path("unused")
        job = BoardJob(device, "abc", 1, {}, device)
        with self.assertRaises(BoardNotReady) as caught:
            RaspberryPi3Board().deliver(job)
        self.assertEqual(caught.exception.step, "copy_artifact")

    def test_unspecified_writes_header_and_file(self):
        import tempfile

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            device = root / "port"
            artifact = root / "artifact"
            artifact.write_bytes(b"zip")
            job = BoardJob(device, "abc", 3, {"kind": "code"}, artifact)
            UnspecifiedBoard().deliver(job)
            header, body = device.read_bytes().split(b"\n", 1)
            self.assertIn(b'"sha256":"abc"', header)
            self.assertEqual(body, b"zip")
