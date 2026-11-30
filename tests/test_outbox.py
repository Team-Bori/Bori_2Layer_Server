import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import websockets
from websockets.frames import Close

from app.api.ws.spring_session import LinkState, Outbox, run_spring_session
from app.core.config import Settings
from tests.test_command import _FileServer, _sha256
from tests.test_init_connect import _link, _wait_until

SLOT = "usb-esp32_AABB-if00"


def _closed() -> websockets.ConnectionClosed:
    return websockets.ConnectionClosedError(Close(1006, ""), None)


class OutboxTests(unittest.IsolatedAsyncioTestCase):
    async def test_sent_text_is_not_kept(self):
        sent: list[str] = []
        outbox = Outbox()

        async def send(text: str) -> None:
            sent.append(text)

        await outbox.send(send, "a")
        self.assertEqual(sent, ["a"])
        self.assertEqual(len(outbox), 0)

    async def test_text_that_met_a_closed_socket_goes_out_after_reconnect(self):
        outbox = Outbox()

        async def broken(text: str) -> None:
            raise _closed()

        for text in ("a", "b"):
            with self.assertRaises(websockets.ConnectionClosed):
                await outbox.send(broken, text)
        self.assertEqual(len(outbox), 2)

        sent: list[str] = []

        async def send(text: str) -> None:
            sent.append(text)

        await outbox.flush(send)
        self.assertEqual(sent, ["a", "b"])
        self.assertEqual(len(outbox), 0)

    async def test_flush_that_breaks_keeps_what_was_not_sent(self):
        outbox = Outbox()

        async def broken(text: str) -> None:
            raise _closed()

        for text in ("a", "b"):
            with self.assertRaises(websockets.ConnectionClosed):
                await outbox.send(broken, text)

        sent: list[str] = []

        async def send_once(text: str) -> None:
            if sent:
                raise _closed()
            sent.append(text)

        with self.assertRaises(websockets.ConnectionClosed):
            await outbox.flush(send_once)
        self.assertEqual(sent, ["a"])
        self.assertEqual(len(outbox), 1)

    async def test_only_the_newest_answers_are_kept(self):
        outbox = Outbox(limit=2)

        async def broken(text: str) -> None:
            raise _closed()

        for text in ("a", "b", "c"):
            with self.assertRaises(websockets.ConnectionClosed):
                await outbox.send(broken, text)
        sent: list[str] = []

        async def send(text: str) -> None:
            sent.append(text)

        await outbox.flush(send)
        self.assertEqual(sent, ["b", "c"])


class AnswerSurvivesReconnectTests(unittest.IsolatedAsyncioTestCase):
    async def test_answer_of_a_command_arrives_after_the_socket_dropped(self):
        """보드 작업이 도는 중에 스프링 소켓이 끊겨도, 다시 붙으면 그 command 의 답이 간다."""
        files = _FileServer(b"")
        files.start()
        connections = 0
        after_reconnect: list[dict] = []
        board_started = asyncio.Event()
        loop = asyncio.get_running_loop()
        release = asyncio.Event()

        def slow_board(_device, _command):
            loop.call_soon_threadsafe(board_started.set)
            asyncio.run_coroutine_threadsafe(release.wait(), loop).result(timeout=5)
            return {"type": "info", "proto": 2}

        async def handler(websocket):
            nonlocal connections
            connections += 1
            mine = connections
            async for raw in websocket:
                body = json.loads(raw)
                if mine == 1 and body["type"] == "initConnect":
                    await websocket.send(
                        json.dumps(
                            {
                                "type": "command",
                                "requestId": "req-drop",
                                "serialCode": "AABB",
                                "usbSlot": SLOT,
                                "payload": {
                                    "artifactUrl": files.url,
                                    "sha256": _sha256(b""),
                                    "size": 0,
                                    "exec": {"kind": "esp32Uart", "command": "m"},
                                },
                            }
                        )
                    )
                    await board_started.wait()
                    await websocket.close()
                    release.set()
                    return
                if mine > 1:
                    after_reconnect.append(body)

        try:
            with tempfile.TemporaryDirectory() as raw:
                directory = Path(raw)
                _link(directory, SLOT)
                with patch("app.board.esp32.run_uart_command", side_effect=slow_board):
                    async with websockets.serve(handler, "127.0.0.1", 0) as server:
                        port = server.sockets[0].getsockname()[1]
                        settings = Settings(
                            spring_ws_url=f"ws://127.0.0.1:{port}",
                            pi_serial_code="PI-1",
                            usb_by_id_dir=str(directory),
                            usb_poll_seconds=1,
                            artifact_max_bytes=100,
                        )
                        task = asyncio.create_task(run_spring_session(settings, LinkState()))
                        try:
                            await _wait_until(
                                lambda: any(item["type"] == "report" for item in after_reconnect), timeout=8.0
                            )
                        finally:
                            task.cancel()
                            with self.assertRaises(asyncio.CancelledError):
                                await task
        finally:
            files.close()

        self.assertEqual(after_reconnect[0]["type"], "initConnect")
        report = next(item for item in after_reconnect if item["type"] == "report")
        self.assertEqual(report["requestId"], "req-drop")
        self.assertEqual(report["payload"]["uart"], {"type": "info", "proto": 2})


if __name__ == "__main__":
    unittest.main()
