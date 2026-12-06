import asyncio
import hashlib
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import websockets

from app.api.ws.command import on_command
from app.api.ws.spring_session import LinkState, run_spring_session
from app.core.config import Settings
from app.core.registry import PortRegistry
from app.service.command import handle_command
from app.service.report import ReportReader
from app.service.uart_exchange import UartCommandError
from tests.test_init_connect import _link


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _FileServer(threading.Thread):
    def __init__(self, body: bytes) -> None:
        super().__init__(daemon=True)
        self.body = body
        handler = type(
            "Handler",
            (BaseHTTPRequestHandler,),
            {
                "body": body,
                "do_GET": _serve_file,
                "log_message": lambda *args: None,
            },
        )
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/artifact"

    def run(self) -> None:
        self.httpd.serve_forever()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def _serve_file(handler) -> None:
    payload = handler.body
    handler.send_response(200)
    handler.send_header("Content-Length", str(len(payload)))
    handler.end_headers()
    handler.wfile.write(payload)


def _refused_url() -> str:
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return f"http://127.0.0.1:{port}/artifact"


class CommandDecisionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import tempfile

        self._raw = tempfile.TemporaryDirectory()
        self.directory = Path(self._raw.name)
        self.slot = "usb-FTDI_FT232R_A1B2-if00"
        _link(self.directory, self.slot)
        self.registry = PortRegistry()
        self.registry.apply_scan([(self.slot, "A1B2")])

    async def asyncTearDown(self):
        self._raw.cleanup()

    def _command(self, **overrides):
        body = {
            "type": "command",
            "serialCode": "A1B2",
            "usbSlot": self.slot,
            "payload": {
                "artifactUrl": "http://127.0.0.1/unused",
                "sha256": _sha256(b"zip"),
                "size": 3,
                "exec": {"kind": "code"},
            },
        }
        body.update(overrides)
        return body

    async def test_unknown_port(self):
        reply = await handle_command(
            self._command(usbSlot="missing"),
            pi_serial="PI-1",
            registry=self.registry,
            by_id_dir=self.directory,
            max_bytes=100,
        )
        self.assertEqual(reply.code, "UNKNOWN_PORT")
        self.assertEqual((self.directory / "target" / self.slot).read_bytes(), b"")

    async def test_serial_mismatch(self):
        reply = await handle_command(
            self._command(serialCode="OTHER"),
            pi_serial="PI-1",
            registry=self.registry,
            by_id_dir=self.directory,
            max_bytes=100,
        )
        self.assertEqual(reply.code, "UNKNOWN_PORT")

    async def test_port_closed(self):
        self.registry.apply_scan([])
        reply = await handle_command(
            self._command(),
            pi_serial="PI-1",
            registry=self.registry,
            by_id_dir=self.directory,
            max_bytes=100,
        )
        self.assertEqual(reply.code, "PORT_CLOSED")

    async def test_oversize_does_not_download(self):
        reply = await handle_command(
            self._command(),
            pi_serial="PI-1",
            registry=self.registry,
            by_id_dir=self.directory,
            max_bytes=2,
        )
        self.assertEqual(reply.code, "OVERSIZE")
        self.assertEqual((self.directory / "target" / self.slot).read_bytes(), b"")

    async def test_hash_mismatch_does_not_write(self):
        server = _FileServer(b"zip")
        server.start()
        try:
            message = self._command()
            message["payload"]["artifactUrl"] = server.url
            message["payload"]["sha256"] = _sha256(b"nope")
            reply = await handle_command(
                message,
                pi_serial="PI-1",
                registry=self.registry,
                by_id_dir=self.directory,
                max_bytes=100,
            )
        finally:
            server.close()
        self.assertEqual(reply.code, "HASH_MISMATCH")
        self.assertIn("sha256", reply.message)
        self.assertEqual((self.directory / "target" / self.slot).read_bytes(), b"")

    async def test_size_mismatch_is_reported(self):
        server = _FileServer(b"zip")
        server.start()
        try:
            message = self._command(requestId="req-2")
            message["payload"]["artifactUrl"] = server.url
            message["payload"]["size"] = 4
            reply = await handle_command(
                message,
                pi_serial="PI-1",
                registry=self.registry,
                by_id_dir=self.directory,
                max_bytes=100,
            )
        finally:
            server.close()
        self.assertEqual(reply.code, "HASH_MISMATCH")
        self.assertEqual(reply.request_id, "req-2")
        self.assertIn("size", reply.message)
        self.assertEqual((self.directory / "target" / self.slot).read_bytes(), b"")

    async def test_file_larger_than_the_command_size_stops_the_download(self):
        # Regression: L2 (2026-11-22 QA) — 다운로드 크기 상한이 없어 디스크가 찰 수 있었다
        server = _FileServer(b"x" * 500_000)
        server.start()
        try:
            message = self._command(requestId="req-big")
            message["payload"]["artifactUrl"] = server.url
            message["payload"]["size"] = 4
            with patch("app.service.command.artifact_problem") as check:
                reply = await handle_command(
                    message,
                    pi_serial="PI-1",
                    registry=self.registry,
                    by_id_dir=self.directory,
                    max_bytes=100,
                )
        finally:
            server.close()
        # 끝까지 받은 뒤 크기를 비교한 것이 아니라 받는 도중에 멈췄다
        check.assert_not_called()
        self.assertEqual(reply.code, "HASH_MISMATCH")
        self.assertIn("size", reply.message)
        self.assertEqual((self.directory / "target" / self.slot).read_bytes(), b"")

    async def test_download_failure_is_reported_without_raising(self):
        message = self._command(requestId="req-3")
        message["payload"]["artifactUrl"] = _refused_url()
        reply = await handle_command(
            message,
            pi_serial="PI-1",
            registry=self.registry,
            by_id_dir=self.directory,
            max_bytes=100,
        )
        self.assertEqual(reply.code, "DOWNLOAD_FAILED")
        self.assertEqual(reply.request_id, "req-3")
        self.assertEqual((self.directory / "target" / self.slot).read_bytes(), b"")

    async def test_writes_header_and_file_without_changing_exec(self):
        payload = b"zip-bytes"
        server = _FileServer(payload)
        server.start()
        try:
            message = self._command()
            message["payload"].update(
                {
                    "artifactUrl": server.url,
                    "sha256": _sha256(payload),
                    "size": len(payload),
                    "exec": {"kind": "aiModel", "format": "onnx"},
                }
            )
            reply = await handle_command(
                message,
                pi_serial="PI-1",
                registry=self.registry,
                by_id_dir=self.directory,
                max_bytes=100,
            )
        finally:
            server.close()
        self.assertIsNone(reply)
        written = (self.directory / "target" / self.slot).read_bytes()
        header, body = written.split(b"\n", 1)
        self.assertEqual(
            json.loads(header),
            {
                "sha256": _sha256(payload),
                "size": len(payload),
                "exec": {"kind": "aiModel", "format": "onnx"},
            },
        )
        self.assertEqual(body, payload)


class CommandResultTests(unittest.IsolatedAsyncioTestCase):
    """보드가 결과를 내거나 실패했을 때 스프링에 돌아가는 답."""

    async def asyncSetUp(self):
        import tempfile

        self._raw = tempfile.TemporaryDirectory()
        self.directory = Path(self._raw.name)
        self.server = _FileServer(b"")
        self.server.start()

    async def asyncTearDown(self):
        self.server.close()
        self._raw.cleanup()

    async def _run(self, slot: str, serial: str, exec_info: dict, request_id: str | None = "req-9"):
        _link(self.directory, slot)
        registry = PortRegistry()
        registry.apply_scan([(slot, serial)])
        message = {
            "type": "command",
            "serialCode": serial,
            "usbSlot": slot,
            "payload": {"artifactUrl": self.server.url, "sha256": _sha256(b""), "size": 0, "exec": exec_info},
        }
        if request_id is not None:
            message["requestId"] = request_id
        return await handle_command(
            message,
            pi_serial="PI-1",
            registry=registry,
            by_id_dir=self.directory,
            max_bytes=100,
        )

    async def test_board_result_is_a_report_with_the_request_id(self):
        info = {"type": "info", "proto": 2}
        with patch("app.board.esp32.run_uart_command", return_value=info):
            reply = await self._run("usb-esp32_AABB-if00", "AABB", {"kind": "esp32Uart", "command": "m"})
        body = json.loads(reply.model_dump_json(by_alias=True))
        self.assertEqual(body["type"], "report")
        self.assertEqual(body["requestId"], "req-9")
        self.assertEqual(body["serialCode"], "AABB")
        self.assertEqual(body["payload"]["uart"], info)

    async def test_report_request_id_is_null_when_the_command_had_none(self):
        with patch("app.board.esp32.run_uart_command", return_value={"type": "info"}):
            reply = await self._run("usb-esp32_AABB-if00", "AABB", {"kind": "esp32Uart", "command": "m"}, None)
        self.assertIsNone(json.loads(reply.model_dump_json(by_alias=True))["requestId"])

    async def test_board_failure_is_an_exception_with_code_and_message(self):
        with patch("app.board.esp32.run_uart_command", side_effect=UartCommandError("m: 응답 없음")):
            reply = await self._run("usb-esp32_AABB-if00", "AABB", {"kind": "esp32Uart", "command": "m"})
        body = json.loads(reply.model_dump_json(by_alias=True))
        self.assertEqual(body["type"], "BoriException")
        self.assertEqual(body["code"], "UART_FAILED")
        self.assertEqual(body["requestId"], "req-9")
        self.assertEqual(body["message"], "m: 응답 없음")

    async def test_rejected_model_package_is_an_exception(self):
        reply = await self._run("usb-esp32_AABB-if00", "AABB", {"kind": "esp32Model"})
        self.assertEqual(reply.code, "INVALID_PACKAGE")

    async def test_unfinished_board_is_not_supported(self):
        reply = await self._run("usb-rpi3_AABB-if00", "AABB", {})
        self.assertEqual(reply.code, "BOARD_NOT_SUPPORTED")
        self.assertEqual(reply.request_id, "req-9")

    async def test_unexpected_board_error_is_deploy_failed(self):
        with patch("app.board.esp32.Esp32Board.deliver", side_effect=RuntimeError("boom")):
            reply = await self._run("usb-esp32_AABB-if00", "AABB", {"kind": "esp32Model"})
        self.assertEqual(reply.code, "DEPLOY_FAILED")
        self.assertEqual(reply.message, "boom")


class OnCommandTests(unittest.IsolatedAsyncioTestCase):
    async def _send(self, raw: str) -> list[dict]:
        import tempfile

        sent: list[dict] = []

        async def send(text: str) -> None:
            sent.append(json.loads(text))

        with tempfile.TemporaryDirectory() as raw_dir:
            await on_command(
                raw,
                send=send,
                pi_serial="PI-1",
                registry=PortRegistry(),
                by_id_dir=Path(raw_dir),
                max_bytes=100,
                report_reader=ReportReader(),
            )
        return sent

    async def test_text_that_is_not_json_is_answered(self):
        sent = await self._send("{not json")
        self.assertEqual([item["code"] for item in sent], ["INVALID_COMMAND"])
        self.assertIsNone(sent[0]["usbSlot"])
        self.assertIsNone(sent[0]["requestId"])

    async def test_json_that_is_not_an_object_is_answered(self):
        sent = await self._send("[1, 2]")
        self.assertEqual([item["code"] for item in sent], ["INVALID_COMMAND"])

    async def test_other_message_types_are_ignored(self):
        self.assertEqual(await self._send(json.dumps({"type": "ping"})), [])

    async def test_broken_command_is_answered_once(self):
        sent = await self._send(json.dumps({"type": "command", "requestId": "req-4"}))
        self.assertEqual([(item["code"], item["requestId"]) for item in sent], [("INVALID_COMMAND", "req-4")])


class CommandSocketTests(unittest.IsolatedAsyncioTestCase):
    async def test_spring_receives_exception_and_board_receives_file(self):
        import tempfile

        payload = b"model"
        server = _FileServer(payload)
        server.start()
        messages: list[dict] = []

        async def handler(websocket):
            async for raw in websocket:
                body = json.loads(raw)
                messages.append(body)
                if body["type"] == "initConnect":
                    await websocket.send(
                        json.dumps(
                            {
                                "type": "command",
                                "serialCode": "NONE",
                                "usbSlot": "usb-FTDI_FT232R_AAA-if00",
                                "payload": {
                                    "artifactUrl": server.url,
                                    "sha256": _sha256(payload),
                                    "size": len(payload),
                                    "exec": {},
                                },
                            }
                        )
                    )
                    await websocket.send(
                        json.dumps(
                            {
                                "type": "command",
                                "serialCode": "AAA",
                                "usbSlot": "usb-FTDI_FT232R_AAA-if00",
                                "payload": {
                                    "artifactUrl": server.url,
                                    "sha256": _sha256(payload),
                                    "size": len(payload),
                                    "exec": {"kind": "code"},
                                },
                            }
                        )
                    )

        try:
            with tempfile.TemporaryDirectory() as raw:
                directory = Path(raw)
                _link(directory, "usb-FTDI_FT232R_AAA-if00")
                async with websockets.serve(handler, "127.0.0.1", 0) as socket_server:
                    port = socket_server.sockets[0].getsockname()[1]
                    settings = Settings(
                        spring_ws_url=f"ws://127.0.0.1:{port}",
                        pi_serial_code="PI-1",
                        usb_by_id_dir=str(directory),
                        usb_poll_seconds=1,
                        artifact_max_bytes=100,
                    )
                    task = asyncio.create_task(run_spring_session(settings, LinkState()))
                    try:
                        await _wait_until(lambda: any(item["type"] == "BoriException" for item in messages))
                        rejection = next(item for item in messages if item["type"] == "BoriException")
                        self.assertEqual(rejection["code"], "UNKNOWN_PORT")
                        self.assertEqual(rejection["piSerial"], "PI-1")
                        await _wait_until(lambda: (directory / "target" / "usb-FTDI_FT232R_AAA-if00").stat().st_size > 0)
                        written = (directory / "target" / "usb-FTDI_FT232R_AAA-if00").read_bytes()
                        self.assertTrue(written.endswith(payload))
                        self.assertIn(b'"kind":"code"', written)
                    finally:
                        task.cancel()
                        with self.assertRaises(asyncio.CancelledError):
                            await task
        finally:
            server.close()

    async def test_download_failure_keeps_socket_open(self):
        import tempfile

        payload = b"model"
        server = _FileServer(payload)
        server.start()
        slot = "usb-FTDI_FT232R_AAA-if00"
        connections = 0

        def command(url: str) -> str:
            return json.dumps(
                {
                    "type": "command",
                    "serialCode": "AAA",
                    "usbSlot": slot,
                    "payload": {
                        "artifactUrl": url,
                        "sha256": _sha256(payload),
                        "size": len(payload),
                        "exec": {"kind": "code"},
                    },
                }
            )

        async def handler(websocket):
            nonlocal connections
            connections += 1
            async for raw in websocket:
                if json.loads(raw)["type"] == "initConnect" and connections == 1:
                    await websocket.send(command(_refused_url()))
                    await websocket.send(command(server.url))

        try:
            with tempfile.TemporaryDirectory() as raw:
                directory = Path(raw)
                _link(directory, slot)
                async with websockets.serve(handler, "127.0.0.1", 0) as socket_server:
                    port = socket_server.sockets[0].getsockname()[1]
                    settings = Settings(
                        spring_ws_url=f"ws://127.0.0.1:{port}",
                        pi_serial_code="PI-1",
                        usb_by_id_dir=str(directory),
                        usb_poll_seconds=1,
                        artifact_max_bytes=100,
                    )
                    task = asyncio.create_task(run_spring_session(settings, LinkState()))
                    try:
                        await _wait_until(lambda: (directory / "target" / slot).stat().st_size > 0)
                        self.assertTrue((directory / "target" / slot).read_bytes().endswith(payload))
                        self.assertEqual(connections, 1)
                    finally:
                        task.cancel()
                        with self.assertRaises(asyncio.CancelledError):
                            await task
        finally:
            server.close()


async def _wait_until(predicate, timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("timed out")
        await asyncio.sleep(0.02)


if __name__ == "__main__":
    unittest.main()
