import asyncio
import json
import unittest
import urllib.request
from pathlib import Path

import websockets

from app.api.ws.spring_session import LinkState, run_spring_session
from app.core.config import Settings
from tests.spring_adapter import SpringAdapter
from tests.test_init_connect import _link, _wait_until

SLOT = "usb-FTDI_FT232R_AAA-if00"


class SpringAdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_receives_init_connect_and_usb_update(self):
        import tempfile

        adapter = SpringAdapter(echo=False)
        with tempfile.TemporaryDirectory() as raw:
            directory = Path(raw)
            _link(directory, SLOT)
            async with adapter.serve("127.0.0.1", 0) as server:
                port = server.sockets[0].getsockname()[1]
                settings = Settings(
                    spring_ws_url=f"ws://127.0.0.1:{port}",
                    pi_serial_code="PI-1",
                    usb_by_id_dir=str(directory),
                    usb_poll_seconds=0.05,
                )
                task = asyncio.create_task(run_spring_session(settings, LinkState()))
                try:
                    await _wait_until(lambda: any(item["type"] == "initConnect" for item in adapter.messages))
                    first = next(item for item in adapter.messages if item["type"] == "initConnect")
                    self.assertEqual(first["piSerial"], "PI-1")
                    self.assertEqual(
                        first["ports"],
                        [{"usbSlot": SLOT, "serialCode": "AAA", "online": True}],
                    )
                    _link(directory, "usb-FTDI_FT232R_BBB-if00")
                    await _wait_until(lambda: len([item for item in adapter.messages if item["type"] == "initConnect"]) >= 2)
                    ports = adapter.messages[-1]["ports"]
                    self.assertEqual(
                        {item["usbSlot"]: item["online"] for item in ports},
                        {SLOT: True, "usb-FTDI_FT232R_BBB-if00": True},
                    )
                finally:
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task

    async def test_page_shows_messages_sent_on_the_socket(self):
        adapter = SpringAdapter(echo=False)
        async with adapter.serve("127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            page = (
                await asyncio.to_thread(urllib.request.urlopen, f"http://127.0.0.1:{port}/")
            ).read().decode()
            self.assertIn("Bori WebSocket log", page)
            async with websockets.connect(f"ws://127.0.0.1:{port}/log") as viewer:
                async with websockets.connect(f"ws://127.0.0.1:{port}/") as pi:
                    await pi.send(json.dumps({"type": "initConnect", "piSerial": "PI-1", "ports": []}))
                    received = json.loads(await asyncio.wait_for(viewer.recv(), timeout=2))
            self.assertEqual(received["type"], "initConnect")
            self.assertEqual(received["piSerial"], "PI-1")


if __name__ == "__main__":
    unittest.main()
