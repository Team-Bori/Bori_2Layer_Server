import argparse
import asyncio
import json

import websockets
from websockets.http11 import Response

PAGE = """<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<title>Bori WS log</title>
<style>
  body { font-family: ui-monospace, monospace; margin: 24px; background: #111; color: #eee; }
  h1 { font-size: 18px; }
  #status { color: #9c9; }
  pre { background: #1c1c1c; padding: 12px; border-radius: 8px; white-space: pre-wrap; }
</style>
</head>
<body>
<h1>Bori WebSocket log</h1>
<p id="status">연결 중</p>
<div id="log"></div>
<script>
const status = document.getElementById("status");
const log = document.getElementById("log");
const ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/log");
ws.onopen = () => { status.textContent = "수신 중"; };
ws.onclose = () => { status.textContent = "끊김"; };
ws.onmessage = (event) => {
  const pre = document.createElement("pre");
  try {
    pre.textContent = JSON.stringify(JSON.parse(event.data), null, 2);
  } catch (error) {
    pre.textContent = event.data;
  }
  log.prepend(pre);
};
</script>
</body>
</html>
"""


class SpringAdapter:
    def __init__(self, *, echo: bool = True) -> None:
        self.messages: list[dict] = []
        self.echo = echo
        self.viewers: set = set()

    def process_request(self, connection, request) -> Response | None:
        connection.bori_path = request.path.split("?", 1)[0]
        if request.headers.get("Upgrade", "").lower() == "websocket":
            return None
        if connection.bori_path == "/":
            response = connection.respond(200, PAGE)
            response.headers["Content-Type"] = "text/html; charset=utf-8"
            return response
        return connection.respond(404, "not found")

    async def handle(self, websocket) -> None:
        if getattr(websocket, "bori_path", "/") == "/log":
            await self._watch(websocket)
            return
        if self.echo:
            print(f"pi connected {websocket.remote_address}", flush=True)
        async for raw in websocket:
            if isinstance(raw, bytes):
                raw = raw.decode()
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                if self.echo:
                    print(raw, flush=True)
                continue
            if not isinstance(message, dict):
                continue
            self.messages.append(message)
            text = json.dumps(message, ensure_ascii=False)
            if self.echo:
                print(json.dumps(message, ensure_ascii=False, indent=2), flush=True)
            await self._publish(text)

    async def _watch(self, websocket) -> None:
        self.viewers.add(websocket)
        try:
            for message in self.messages:
                await websocket.send(json.dumps(message, ensure_ascii=False))
            async for _ in websocket:
                pass
        finally:
            self.viewers.discard(websocket)

    async def _publish(self, text: str) -> None:
        for viewer in list(self.viewers):
            try:
                await viewer.send(text)
            except websockets.ConnectionClosed:
                self.viewers.discard(viewer)

    def serve(self, host: str = "0.0.0.0", port: int = 8080):
        return websockets.serve(self.handle, host, port, process_request=self.process_request)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()

    async def run() -> None:
        adapter = SpringAdapter()
        async with adapter.serve(args.host, args.port):
            print(f"listening ws://{args.host}:{args.port}", flush=True)
            print(f"log http://127.0.0.1:{args.port}/", flush=True)
            await asyncio.Future()

    asyncio.run(run())


if __name__ == "__main__":
    main()
