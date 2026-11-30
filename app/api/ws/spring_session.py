import asyncio
import logging
from contextlib import suppress
from pathlib import Path

import websockets

from app.api.ws.command import on_command
from app.api.ws.init_connect import send_init_connect, watch_ports
from app.api.ws.report import watch_reports
from app.core.config import Settings
from app.core.pi_serial import read_pi_serial
from app.core.registry import PortRegistry
from app.core.usb_scan import scan_ports
from app.service.report import ReportReader

log = logging.getLogger(__name__)

# 끊긴 동안 보내지 못한 command 의 답을 이만큼까지 들고 있다가 다시 붙으면 보낸다.
OUTBOX_LIMIT = 20


class Outbox:
    """command 의 답(report, BoriException)을 소켓이 끊겨도 잃지 않게 한다.

    모델을 쓰는 데 몇 분이 걸려서 그 사이 소켓이 끊길 수 있다. 답에는 requestId 가 있어 늦게 가도 스프링이 짝을 맞춘다.
    """

    def __init__(self, limit: int = OUTBOX_LIMIT) -> None:
        self._limit = limit
        self._waiting: list[str] = []

    def __len__(self) -> int:
        return len(self._waiting)

    async def send(self, send, text: str) -> None:
        try:
            await send(text)
        except websockets.ConnectionClosed:
            self._waiting.append(text)
            del self._waiting[: -self._limit]
            raise

    async def flush(self, send) -> None:
        while self._waiting:
            await send(self._waiting[0])
            self._waiting.pop(0)


class LinkState:
    def __init__(self) -> None:
        self.pi_serial: str | None = None


def auth_headers(token: str) -> dict[str, str]:
    """스프링이 접속을 받을 때 확인하는 토큰. 없으면 헤더를 붙이지 않는다."""
    token = token.strip()
    return {"Authorization": f"Bearer {token}"} if token else {}


async def run_spring_session(settings: Settings, state: LinkState) -> None:
    try:
        state.pi_serial = read_pi_serial(settings.pi_serial_code)
    except RuntimeError:
        log.exception("파이 시리얼을 읽지 못했습니다.")
        return

    if not settings.spring_ws_url:
        log.warning("SPRING_WS_URL이 없어 스프링 소켓을 열지 않습니다.")
        return

    by_id_dir = Path(settings.usb_by_id_dir)
    registry = PortRegistry()
    report_reader = ReportReader()
    outbox = Outbox()

    while True:
        try:
            async with websockets.connect(
                settings.spring_ws_url,
                additional_headers=auth_headers(settings.spring_ws_token),
            ) as websocket:
                registry.apply_scan(scan_ports(by_id_dir))
                await send_init_connect(websocket.send, state.pi_serial, registry)
                if len(outbox):
                    log.info("끊긴 동안 보내지 못한 답 %d개를 보냅니다.", len(outbox))
                    await outbox.flush(websocket.send)

                async def answer(text: str, send=websocket.send) -> None:
                    await outbox.send(send, text)

                watch = asyncio.create_task(
                    watch_ports(
                        by_id_dir,
                        registry,
                        settings.usb_poll_seconds,
                        websocket.send,
                        state.pi_serial,
                    )
                )
                reports = asyncio.create_task(
                    watch_reports(
                        by_id_dir,
                        registry,
                        report_reader,
                        state.pi_serial,
                        settings.usb_poll_seconds,
                        websocket.send,
                    )
                )
                try:
                    async for raw in websocket:
                        await on_command(
                            raw,
                            send=answer,
                            pi_serial=state.pi_serial,
                            registry=registry,
                            by_id_dir=by_id_dir,
                            max_bytes=settings.artifact_max_bytes,
                            report_reader=report_reader,
                        )
                finally:
                    watch.cancel()
                    reports.cancel()
                    with suppress(asyncio.CancelledError):
                        await watch
                    with suppress(asyncio.CancelledError):
                        await reports
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("스프링 소켓이 끊겼습니다. 다시 연결합니다.")
            await asyncio.sleep(3)
