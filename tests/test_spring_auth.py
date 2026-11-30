import asyncio
import tempfile
import unittest

import websockets

from app.api.ws.spring_session import LinkState, auth_headers, run_spring_session
from app.core.config import Settings


class AuthHeaderTests(unittest.TestCase):
    def test_token_becomes_a_bearer_header(self):
        self.assertEqual(auth_headers(" abc "), {"Authorization": "Bearer abc"})

    def test_no_token_means_no_header(self):
        self.assertEqual(auth_headers(""), {})


class SpringHandshakeTests(unittest.IsolatedAsyncioTestCase):
    async def _authorization_seen_by_spring(self, token: str) -> str | None:
        seen = asyncio.get_running_loop().create_future()

        async def handler(websocket):
            if not seen.done():
                seen.set_result(websocket.request.headers.get("Authorization"))
            await websocket.wait_closed()

        with tempfile.TemporaryDirectory() as by_id:
            async with websockets.serve(handler, "127.0.0.1", 0) as server:
                port = server.sockets[0].getsockname()[1]
                settings = Settings(
                    _env_file=None,
                    spring_ws_url=f"ws://127.0.0.1:{port}",
                    spring_ws_token=token,
                    pi_serial_code="pi-test",
                    usb_by_id_dir=by_id,
                )
                session = asyncio.create_task(run_spring_session(settings, LinkState()))
                try:
                    return await asyncio.wait_for(seen, 5)
                finally:
                    session.cancel()
                    await asyncio.gather(session, return_exceptions=True)

    async def test_pi_sends_the_token_when_it_connects(self):
        self.assertEqual(await self._authorization_seen_by_spring("secret"), "Bearer secret")

    async def test_pi_sends_no_header_without_a_token(self):
        self.assertIsNone(await self._authorization_seen_by_spring(""))
