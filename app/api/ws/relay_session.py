"""실제 스프링(Bori_1Layer_Server)과 말하는 세션.

기준 문서는 그 저장소의 docs/protocol/l1-l2-websocket.md 다.
hello → (deploy + 파일 조각) → deploy_progress → metric → stop → session_ended 순서로 흐른다.
"""

import asyncio
import json
import logging
import shutil
import tempfile
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import websockets

from app.api.ws.spring_session import LinkState, auth_headers
from app.board import BoardFailure, BoardNotReady, FinalBoard, board_for
from app.core.config import Settings
from app.core.pi_serial import read_pi_serial
from app.core.registry import PortRegistry
from app.core.usb_scan import scan_ports
from app.schema.relay import envelope, now_iso
from app.service.file_transfer import FileTransfer, split_frame

log = logging.getLogger(__name__)

AGENT_VERSION = "0.2.0"
RECONNECT_MAX_SECONDS = 30
MAX_PENDING_SAMPLES = 60
OUTBOX_LIMIT = 50
SAMPLE_FAILURES_BEFORE_GIVING_UP = 3
# 끊긴 동안에는 버려도 되는 것. 나머지(deploy_progress, file_ack, session_ended)는 들고 있다가 다시 보낸다.
_DROPPABLE = {"ping", "metric", "serial_log", "board_attached", "board_detached", "error"}


@dataclass
class Session:
    session_id: int
    serial_code: str
    usb_slot: str
    transfer_id: str
    workdir: Path
    model_path: str = ""
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    stop_reason: str | None = None
    error: str | None = None
    task: asyncio.Task | None = None
    after: asyncio.Task | None = None  # 같은 보드에서 정리 중인 앞 세션
    transfer: FileTransfer | None = None
    count: int = 0
    fps: list[float] = field(default_factory=list)
    accuracy: float | None = None
    pending: list[dict] = field(default_factory=list)

    def summary(self) -> dict:
        return {
            "inferenceCount": self.count,
            "avgFps": round(sum(self.fps) / len(self.fps), 3) if self.fps else None,
            "avgAccuracyPct": self.accuracy,
        }


class RelayAgent:
    def __init__(
        self,
        settings: Settings,
        pi_serial: str,
        *,
        pick_board: Callable[[str], FinalBoard] = board_for,
    ) -> None:
        self._settings = settings
        self._pi_serial = pi_serial
        self._pick_board = pick_board
        self._by_id_dir = Path(settings.usb_by_id_dir)
        self._registry = PortRegistry()
        self._sessions: dict[int, Session] = {}
        self._outbox: list[str] = []
        self._ws: Any = None
        self._ready = False
        self._ping_seconds = 10.0
        self._metric_seconds = 1.0
        # 보드 사양(hello.boards[].info). 처음 보는 보드에 한 번 묻고, 뽑히면 잊는다.
        self._specs: dict[str, dict] = {}
        self._ask_specs_after: dict[str, float] = {}

    # ── 연결 ────────────────────────────────────────────────

    async def run(self) -> None:
        watch = asyncio.create_task(self._watch_ports())
        specs = asyncio.create_task(self._learn_specs())
        delay = 1
        try:
            while True:
                try:
                    await self._connect_once()
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    log.warning("스프링 소켓이 끊겼습니다: %s", error)
                if self._ready:
                    delay = 1
                self._ready = False
                log.info("%d초 뒤 다시 연결합니다.", delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, RECONNECT_MAX_SECONDS)
        finally:
            watch.cancel()
            specs.cancel()
            for session in list(self._sessions.values()):
                if session.task:
                    session.task.cancel()

    async def _connect_once(self) -> None:
        async with websockets.connect(
            self._settings.spring_ws_url,
            additional_headers=auth_headers(self._settings.spring_ws_token),
        ) as websocket:
            self._registry.apply_scan(scan_ports(self._by_id_dir))
            await websocket.send(envelope("hello", self._hello()))
            self._ws = websocket
            ping = asyncio.create_task(self._ping_loop())
            try:
                async for raw in websocket:
                    try:
                        if isinstance(raw, bytes):
                            self._on_chunk(raw)
                        else:
                            await self._on_text(raw)
                    except Exception:
                        # 메시지 하나 때문에 연결을 잃으면 안 된다
                        log.exception("스프링 메시지를 처리하지 못했습니다.")
            finally:
                self._ws = None
                ping.cancel()
                with suppress(asyncio.CancelledError):
                    await ping

    def _hello(self) -> dict:
        return {
            "agentVersion": AGENT_VERSION,
            "piSerial": self._pi_serial,
            "boards": [
                self._board_report(link.serial_code, link.usb_slot)
                for link in self._registry.ports()
                if link.online and link.serial_code
            ],
            "runningSessions": [
                {"sessionId": session.session_id, "serialCode": session.serial_code}
                for session in self._sessions.values()
                if not session.stop.is_set()
            ],
        }

    async def _ping_loop(self) -> None:
        while True:
            await asyncio.sleep(self._ping_seconds)
            if self._ready:
                await self._emit("ping", {})

    async def _emit(self, message_type: str, data: dict, reply_to: str | None = None) -> bool:
        """보냈으면 True. 끊겨 있으면 꼭 가야 하는 것만 들고 있는다."""
        text = envelope(message_type, data, reply_to)
        if self._ready and self._ws is not None:
            try:
                await self._ws.send(text)
                return True
            except websockets.ConnectionClosed:
                pass
        if message_type not in _DROPPABLE:
            self._outbox.append(text)
            del self._outbox[:-OUTBOX_LIMIT]
        return False

    async def _flush_outbox(self) -> None:
        while self._outbox and self._ws is not None:
            await self._ws.send(self._outbox[0])
            self._outbox.pop(0)

    # ── 보드 꽂힘/뽑힘 ──────────────────────────────────────

    async def _watch_ports(self) -> None:
        while True:
            await asyncio.sleep(self._settings.usb_poll_seconds)
            try:
                await self._scan()
            except Exception:
                log.exception("USB 포트를 살피다 실패했습니다.")

    def _online(self) -> dict[str, str]:
        return {link.serial_code: link.usb_slot for link in self._registry.ports() if link.online and link.serial_code}

    async def _scan(self) -> None:
        before = self._online()
        if not self._registry.apply_scan(scan_ports(self._by_id_dir)):
            return
        after = self._online()
        for serial in before.keys() - after.keys():
            # 같은 시리얼로 다른 보드가 꽂힐 수 있어서 사양을 다시 묻게 한다
            self._specs.pop(serial, None)
            self._ask_specs_after.pop(serial, None)
            for session in self._sessions.values():
                if session.serial_code == serial and not session.stop.is_set():
                    self._request_stop(session, "failed", "보드가 뽑혔습니다.")
            await self._emit("board_detached", {"serialCode": serial, "reason": "unplugged"})
        for serial in after.keys() - before.keys():
            await self._emit("board_attached", self._board_report(serial, after[serial]))

    def _board_report(self, serial: str, usb_slot: str) -> dict:
        report = {"serialCode": serial, "usbSlot": usb_slot}
        if serial in self._specs:
            report["info"] = self._specs[serial]
        return report

    async def _learn_specs(self) -> None:
        """꽂힌 보드에 사양을 묻는다. 알게 되면 board_attached 를 info 와 함께 다시 보낸다."""
        while True:
            await asyncio.sleep(self._settings.usb_poll_seconds)
            try:
                await self._ask_specs_once()
            except Exception:
                log.exception("보드 사양을 묻다 실패했습니다.")

    async def _ask_specs_once(self) -> None:
        now = asyncio.get_running_loop().time()
        for serial, usb_slot in self._online().items():
            if serial in self._specs or now < self._ask_specs_after.get(serial, 0.0):
                continue
            # 세션이 보드 포트를 쓰는 동안(멈추는 중 포함)에는 끼어들지 않는다
            if any(session.serial_code == serial for session in self._sessions.values()):
                continue
            board = self._pick_board(usb_slot)
            spec = await asyncio.to_thread(board.describe, self._by_id_dir / usb_slot)
            if self._online().get(serial) != usb_slot or any(s.serial_code == serial for s in self._sessions.values()):
                continue
            if not spec:
                self._ask_specs_after[serial] = now + self._settings.board_describe_retry_seconds
                continue
            self._specs[serial] = spec
            log.info("보드 %s 사양: %s", serial, spec)
            if self._ready:
                await self._emit("board_attached", self._board_report(serial, usb_slot))

    # ── 스프링이 보낸 메시지 ────────────────────────────────

    async def _on_text(self, raw: str) -> None:
        try:
            message = json.loads(raw)
        except json.JSONDecodeError:
            message = None
        if not isinstance(message, dict) or not isinstance(message.get("type"), str):
            await self._emit("error", {"code": "INVALID_PAYLOAD", "message": "invalid json envelope"})
            return
        message_type, message_id = message["type"], message.get("id")
        data = message.get("data") if isinstance(message.get("data"), dict) else {}

        if message_type == "hello_ack":
            self._ping_seconds = float(data.get("pingIntervalSec") or 10)
            self._metric_seconds = float(data.get("metricIntervalMs") or 1000) / 1000.0
            if data.get("unknownBoards"):
                log.warning("스프링에 등록되지 않은 보드: %s", data["unknownBoards"])
            self._ready = True
            log.info("스프링과 연결됐습니다 (piId %s).", data.get("piId"))
            await self._flush_outbox()
        elif message_type == "pong":
            pass
        elif message_type == "deploy":
            await self._on_deploy(data, message_id)
        elif message_type == "file_begin":
            self._on_file_begin(data)
        elif message_type == "file_end":
            await self._on_file_end(data)
        elif message_type == "stop":
            await self._on_stop(data, message_id)
        elif message_type == "error":
            log.warning("스프링 error (replyTo=%s): %s %s", message.get("replyTo"), data.get("code"), data.get("message"))
        else:
            await self._emit("error", {"code": "UNKNOWN_TYPE", "message": f"unknown type: {message_type}"}, message_id)

    async def _on_deploy(self, data: dict, message_id: str | None) -> None:
        session_id, serial = data.get("sessionId"), data.get("serialCode")
        model = data.get("model") if isinstance(data.get("model"), dict) else {}
        transfer_id = model.get("transferId")
        if not isinstance(session_id, int) or not isinstance(serial, str) or not isinstance(transfer_id, str):
            await self._emit(
                "error",
                {"code": "INVALID_PAYLOAD", "message": "sessionId, serialCode, model.transferId are required"},
                message_id,
            )
            return
        usb_slot = self._online().get(serial)
        if usb_slot is None:
            await self._emit("error", {"code": "BOARD_NOT_FOUND", "message": serial}, message_id)
            return
        earlier = [s for s in self._sessions.values() if s.serial_code == serial]
        busy = next((s for s in earlier if not s.stop.is_set()), None)
        if busy is not None:
            await self._emit(
                "error",
                {"code": "BOARD_BUSY", "message": f"board {serial} is running session {busy.session_id}"},
                message_id,
            )
            return
        self._sessions[session_id] = Session(
            session_id=session_id,
            serial_code=serial,
            usb_slot=usb_slot,
            transfer_id=transfer_id.lower(),
            workdir=Path(tempfile.mkdtemp(prefix="bori-session-")),
            model_path=model.get("path") if isinstance(model.get("path"), str) else "",
            after=next((s.task for s in earlier if s.task is not None), None),
        )
        log.info("세션 %s 배포 시작: 보드 %s, 모델 %s", session_id, serial, model.get("name"))

    def _session_of_transfer(self, transfer_id: Any) -> Session | None:
        if not isinstance(transfer_id, str):
            return None
        return next((s for s in self._sessions.values() if s.transfer_id == transfer_id.lower()), None)

    def _on_file_begin(self, data: dict) -> None:
        session = self._session_of_transfer(data.get("transferId"))
        if session is None or session.task is not None:
            return
        if session.transfer is not None:
            session.transfer.discard()  # 검증에 실패해 스프링이 다시 보내는 경우
        session.transfer = FileTransfer(
            session.workdir / "model.zip",
            size=int(data.get("sizeBytes") or 0),
            sha256=str(data.get("sha256") or ""),
            chunk_count=data.get("chunkCount") if isinstance(data.get("chunkCount"), int) else None,
            max_bytes=self._settings.artifact_max_bytes,
        )

    def _on_chunk(self, frame: bytes) -> None:
        parts = split_frame(frame)
        if parts is None:
            return
        session = self._session_of_transfer(parts[0])
        if session is not None and session.transfer is not None and session.task is None:
            session.transfer.add(parts[1], parts[2])

    async def _on_file_end(self, data: dict) -> None:
        transfer_id = data.get("transferId")
        session = self._session_of_transfer(transfer_id)
        if session is None or session.transfer is None or session.task is not None:
            await self._emit("file_ack", {"transferId": transfer_id, "ok": False, "error": "MISSING_CHUNK"})
            return
        problem = session.transfer.finish()
        if problem is not None:
            log.warning("세션 %s 파일 검증 실패: %s", session.session_id, problem)
            session.transfer.discard()
            session.transfer = None
            await self._emit("file_ack", {"transferId": transfer_id, "ok": False, "error": problem})
            return
        await self._emit("file_ack", {"transferId": transfer_id, "ok": True})
        session.task = asyncio.create_task(self._run_session(session, session.transfer.path))

    async def _on_stop(self, data: dict, message_id: str | None) -> None:
        session = self._sessions.get(data.get("sessionId"))
        if session is None:
            await self._emit("error", {"code": "SESSION_NOT_FOUND", "message": str(data.get("sessionId"))}, message_id)
            return
        self._request_stop(session, str(data.get("reason") or "normal"), None)
        if session.task is None:
            # 아직 파일을 받는 중이라 보드는 건드리지 않았다
            await self._finish(session)

    def _request_stop(self, session: Session, reason: str, error: str | None) -> None:
        if not session.stop.is_set():
            session.stop_reason, session.error = reason, error
            session.stop.set()

    # ── 세션 하나의 일생 ────────────────────────────────────

    async def _progress(self, session: Session, step: str, state: str, message: str | None = None) -> None:
        await self._emit(
            "deploy_progress",
            {"sessionId": session.session_id, "step": step, "state": state, "message": message},
        )

    async def _finish(self, session: Session) -> None:
        self._sessions.pop(session.session_id, None)
        if session.transfer is not None:
            session.transfer.discard()
        shutil.rmtree(session.workdir, ignore_errors=True)
        await self._emit(
            "session_ended",
            {
                "sessionId": session.session_id,
                "reason": session.stop_reason or "normal",
                "summary": session.summary(),
                "error": session.error,
            },
        )
        log.info("세션 %s 끝 (%s) %s", session.session_id, session.stop_reason or "normal", session.error or "")

    async def _run_session(self, session: Session, archive: Path) -> None:
        # 보드에 닿는 호출은 스레드에서 끝까지 돌린다. 모델을 쓰는 도중에는 멈출 수 없다.
        step: str | None = "install"
        try:
            if session.after is not None:
                if not session.after.done():
                    # 앞 세션이 모델을 쓰는 중이면 끝날 때까지 기다린다. 화면이 멈춘 것처럼 보이지 않게 이유를 알린다.
                    await self._progress(session, "transfer", "started", "보드가 이전 작업을 마무리하는 중입니다.")
                await asyncio.wait([session.after])
            await self._progress(session, "transfer", "done")
            if session.stop.is_set():
                return
            board = self._pick_board(session.usb_slot)
            device = self._by_id_dir / session.usb_slot

            await self._progress(session, "install", "started")
            await asyncio.to_thread(board.install, device, archive, session.workdir, session.model_path)
            await self._progress(session, "install", "done")
            if session.stop.is_set():
                return

            step = "run"
            await self._progress(session, "run", "started")
            first = await asyncio.to_thread(board.sample, device)
            await self._progress(session, "run", "done")
            step = None
            await self._record(session, first)

            if not session.stop.is_set():
                await self._emit("serial_log", {"sessionId": session.session_id, "lines": ["정확도를 재는 중입니다…"]})
                session.accuracy = await asyncio.to_thread(board.evaluate, device)
                shown = "잴 수 없는 모델" if session.accuracy is None else f"{session.accuracy} %"
                await self._emit("serial_log", {"sessionId": session.session_id, "lines": [f"정확도: {shown}"]})

            failures = 0
            while not session.stop.is_set():
                with suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(session.stop.wait(), self._metric_seconds)
                    break
                try:
                    sample = await asyncio.to_thread(board.sample, device)
                except BoardFailure:
                    failures += 1
                    if failures >= SAMPLE_FAILURES_BEFORE_GIVING_UP:
                        raise
                    continue
                failures = 0
                await self._record(session, sample)
        except asyncio.CancelledError:
            raise
        except BoardNotReady:
            await self._fail(session, step, "이 릴레이 Pi 는 이 보드 기종을 아직 지원하지 않습니다 (ESP32 만 지원).")
        except BoardFailure as failure:
            await self._fail(session, step, f"{failure.message} ({failure.code})")
        except Exception as error:
            log.exception("세션 %s 처리 중 예기치 않은 오류", session.session_id)
            await self._fail(session, step, str(error))
        finally:
            if session.session_id in self._sessions:
                await self._finish(session)

    async def _fail(self, session: Session, step: str | None, message: str) -> None:
        log.error("세션 %s 실패 (%s): %s", session.session_id, step or "실행 중", message)
        if step is not None:
            await self._progress(session, step, "failed", message)
        if not session.stop.is_set():
            self._request_stop(session, "failed", message)

    async def _record(self, session: Session, sample: dict) -> None:
        session.count += 1
        if isinstance(sample.get("fps"), (int, float)):
            session.fps.append(float(sample["fps"]))
        session.pending.append(
            {
                "t": now_iso(),
                "fps": sample.get("fps"),
                "latencyMs": sample.get("latencyMs"),
                "accuracyPct": session.accuracy,
                "memPct": sample.get("memPct"),
                "cpuPct": None,
                "tempC": None,
                "powerW": None,
            }
        )
        del session.pending[:-MAX_PENDING_SAMPLES]
        # 끊긴 동안 밀린 샘플은 다음에 한꺼번에 간다
        if await self._emit("metric", {"sessionId": session.session_id, "samples": list(session.pending)}):
            session.pending.clear()
        if sample.get("line"):
            await self._emit(
                "serial_log",
                {"sessionId": session.session_id, "lines": [f"infer #{session.count} · {sample['line']}"]},
            )


async def run_relay_session(settings: Settings, state: LinkState) -> None:
    try:
        state.pi_serial = read_pi_serial(settings.pi_serial_code)
    except RuntimeError:
        log.exception("파이 시리얼을 읽지 못했습니다.")
        return
    if not settings.spring_ws_url:
        log.warning("SPRING_WS_URL이 없어 스프링 소켓을 열지 않습니다.")
        return
    await RelayAgent(settings, state.pi_serial).run()
