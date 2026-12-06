import asyncio
import hashlib
import io
import json
import tempfile
import threading
import unittest
import uuid
import zipfile
from pathlib import Path

import websockets

from app.api.ws.relay_session import RelayAgent
from app.board import BoardFailure, FinalBoard
from app.core.config import Settings
from app.service.file_transfer import FileTransfer, split_frame
from app.service.model_archive import ArchiveError, extract_board_file, read_manifest

SLOT = "usb-1a86_USB_Single_Serial_ABC123-if00"
SERIAL = "ABC123"


def _zip(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for name, body in files.items():
            bundle.writestr(name, body)
    return buffer.getvalue()


class ManifestTests(unittest.TestCase):
    def test_flat_yaml_is_read(self):
        text = "# MCU\nformat: tflite-micro\nfirmware: 'build/model.bin'   # 보드에 올릴 파일\n"
        self.assertEqual(read_manifest(text), {"format": "tflite-micro", "firmware": "build/model.bin"})

    def test_file_named_by_manifest_is_taken_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "a.zip"
            archive.write_bytes(_zip({"repo-HEAD/bori.yaml": b"firmware: build/m.bin\n", "repo-HEAD/build/m.bin": b"BTF1x"}))
            manifest = extract_board_file(archive, Path(tmp) / "out.bin", 1024)
            self.assertEqual((Path(tmp) / "out.bin").read_bytes(), b"BTF1x")
            self.assertEqual(manifest["firmware"], "build/m.bin")

    def _problem(self, files: dict[str, bytes], max_bytes: int = 1024, folder: str = "") -> str:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "a.zip"
            archive.write_bytes(_zip(files))
            with self.assertRaises(ArchiveError) as caught:
                extract_board_file(archive, Path(tmp) / "out.bin", max_bytes, folder)
            return str(caught.exception)

    def test_missing_manifest_missing_key_missing_file_are_refused(self):
        self.assertIn("bori.yaml 이 없습니다", self._problem({"r/readme.md": b""}))
        self.assertIn("firmware 항목", self._problem({"r/bori.yaml": b"format: tflite\n"}))
        self.assertIn("저장소에 없습니다", self._problem({"r/bori.yaml": b"firmware: nope.bin\n"}))

    def test_manifest_in_a_sub_folder_is_found_by_path(self):
        files = {
            "Bori_ESP32-main/bori.yaml": b"firmware: wrong.bin\n",
            "Bori_ESP32-main/models/kws/bori.yaml": b"format: tflite-micro\nfirmware: default_model.bin\n",
            "Bori_ESP32-main/models/kws/default_model.bin": b"BTF1-kws",
            "Bori_ESP32-main/models/person/bori.yaml": b"firmware: default_model.bin\n",
            "Bori_ESP32-main/models/person/default_model.bin": b"BTF1-person",
        }
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "a.zip"
            archive.write_bytes(_zip(files))
            for folder in ("models/kws", "/models/kws/"):
                extract_board_file(archive, Path(tmp) / "out.bin", 1024, folder)
                self.assertEqual((Path(tmp) / "out.bin").read_bytes(), b"BTF1-kws")

    def test_wrong_or_escaping_path_is_refused(self):
        files = {"r/models/kws/bori.yaml": b"firmware: ../../../x.bin\n", "x.bin": b"x"}
        self.assertIn("'models/nope' 폴더에 bori.yaml 이 없습니다", self._problem(files, folder="models/nope"))
        self.assertIn("저장소 밖", self._problem(files, folder="../etc"))
        self.assertIn("저장소 밖", self._problem(files, folder="models/kws"))

    def test_path_outside_the_repository_is_refused(self):
        files = {"r/bori.yaml": b"firmware: ../other/x.bin\n", "other/x.bin": b"x"}
        self.assertIn("저장소 밖", self._problem(files))

    def test_file_larger_than_the_model_slot_is_refused(self):
        files = {"r/bori.yaml": b"firmware: m.bin\n", "r/m.bin": b"x" * 2000}
        self.assertIn("보다 큽니다", self._problem(files))


class FileTransferTests(unittest.TestCase):
    def _transfer(self, tmp: str, body: bytes, **changes) -> FileTransfer:
        values = {"size": len(body), "sha256": hashlib.sha256(body).hexdigest(), "chunk_count": 2, "max_bytes": 1000}
        values.update(changes)
        return FileTransfer(Path(tmp) / "f", **values)

    def test_frame_is_split_into_id_seq_payload(self):
        transfer_id = uuid.uuid4()
        frame = transfer_id.bytes + (7).to_bytes(4, "big") + b"abc"
        self.assertEqual(split_frame(frame), (str(transfer_id), 7, b"abc"))
        self.assertIsNone(split_frame(b"short"))

    def test_chunks_in_order_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            transfer = self._transfer(tmp, b"hello world")
            transfer.add(0, b"hello ")
            transfer.add(1, b"world")
            self.assertIsNone(transfer.finish())
            self.assertEqual(transfer.path.read_bytes(), b"hello world")

    def test_each_problem_has_its_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            skipped = self._transfer(tmp, b"hello world")
            skipped.add(1, b"world")
            self.assertEqual(skipped.finish(), "MISSING_CHUNK")

            short = self._transfer(tmp, b"hello world", size=99)
            short.add(0, b"hello ")
            short.add(1, b"world")
            self.assertEqual(short.finish(), "SIZE_MISMATCH")

            wrong = self._transfer(tmp, b"hello world", sha256="00")
            wrong.add(0, b"hello ")
            wrong.add(1, b"world")
            self.assertEqual(wrong.finish(), "SHA256_MISMATCH")

            huge = self._transfer(tmp, b"hello world", max_bytes=5)
            huge.add(0, b"hello ")
            self.assertEqual(huge.finish(), "DISK_FULL")


class _FakeBoard(FinalBoard):
    kind = "fake"

    def __init__(self, install_error: BoardFailure | None = None) -> None:
        self.installed: bytes | None = None
        self.install_error = install_error
        self.info: dict | None = None
        self.described = 0
        self.gate: threading.Event | None = None
        self.installing = threading.Event()

    @classmethod
    def matches(cls, usb_slot: str) -> bool:
        return True

    def deliver(self, job):
        return None

    def describe(self, device: Path) -> dict | None:
        self.described += 1
        return self.info

    def install(self, device: Path, archive: Path, workdir: Path, folder: str = "") -> None:
        self.installing.set()
        if self.gate is not None:
            # 모델 쓰기가 오래 걸리는 것처럼 시험이 풀어 줄 때까지 붙잡는다
            self.gate.wait(5)
        if self.install_error:
            raise self.install_error
        self.installed = archive.read_bytes()
        self.folder = folder

    def sample(self, device: Path) -> dict:
        return {"fps": 10.0, "latencyMs": 100.0, "memPct": 50.0, "line": "100 ms"}

    def evaluate(self, device: Path) -> float | None:
        return 90.0


class _Spring:
    """가짜 스프링. 파이가 보낸 메시지를 쌓고, 시험이 시키는 대로 보낸다."""

    def __init__(self) -> None:
        self.received: list[dict] = []
        self.authorization: str | None = None
        self.socket = None
        self.connected = asyncio.Event()

    async def handler(self, websocket) -> None:
        self.authorization = websocket.request.headers.get("Authorization")
        self.socket = websocket
        self.connected.set()
        async for raw in websocket:
            message = json.loads(raw)
            self.received.append(message)
            if message["type"] == "hello":
                await self.send("hello_ack", {"piId": 1, "pingIntervalSec": 10, "metricIntervalMs": 20, "unknownBoards": []}, message["id"])

    async def send(self, message_type: str, data: dict, reply_to: str | None = None) -> str:
        message_id = str(uuid.uuid4())
        await self.socket.send(json.dumps({"type": message_type, "id": message_id, "replyTo": reply_to, "ts": "2026-11-30T00:00:00.000Z", "data": data}))
        return message_id

    async def send_file(self, transfer_id: uuid.UUID, body: bytes, *, sha256: str | None = None) -> None:
        chunks = [body[i : i + 4] for i in range(0, len(body), 4)]
        await self.send("file_begin", {"transferId": str(transfer_id), "fileName": "model.zip", "sizeBytes": len(body), "sha256": sha256 or hashlib.sha256(body).hexdigest(), "chunkSize": 4, "chunkCount": len(chunks)})
        for seq, chunk in enumerate(chunks):
            await self.socket.send(transfer_id.bytes + seq.to_bytes(4, "big") + chunk)
        await self.send("file_end", {"transferId": str(transfer_id)})

    def of(self, message_type: str) -> list[dict]:
        return [m for m in self.received if m["type"] == message_type]

    async def wait_for(self, message_type: str, count: int = 1) -> list[dict]:
        for _ in range(500):
            if len(self.of(message_type)) >= count:
                return self.of(message_type)
            await asyncio.sleep(0.01)
        raise AssertionError(f"{message_type} 가 {count}개 오지 않았습니다: {[m['type'] for m in self.received]}")


class RelayAgentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.by_id = Path(self.tmp.name)
        (self.by_id / SLOT).touch()
        self.spring = _Spring()
        self.board = _FakeBoard()
        self.server = await websockets.serve(self.spring.handler, "127.0.0.1", 0)
        port = self.server.sockets[0].getsockname()[1]
        settings = Settings(
            _env_file=None,
            spring_ws_url=f"ws://127.0.0.1:{port}",
            spring_ws_token="secret",
            usb_by_id_dir=str(self.by_id),
            usb_poll_seconds=0.02,
            board_describe_retry_seconds=0.05,
        )
        self.agent = RelayAgent(settings, "pi-test", pick_board=lambda slot: self.board)
        self.task = asyncio.create_task(self.agent.run())
        await self.spring.wait_for("hello")
        await asyncio.sleep(0.05)

    async def asyncTearDown(self) -> None:
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        self.server.close()
        await self.server.wait_closed()
        self.tmp.cleanup()

    async def _deploy(self, session_id: int = 7, body: bytes = b"zip-bytes!") -> tuple[str, uuid.UUID]:
        transfer_id = uuid.uuid4()
        deploy_id = await self.spring.send("deploy", {"sessionId": session_id, "serialCode": SERIAL, "boardType": "mcu", "model": {"source": "verified", "name": "kws", "format": "tflite-micro", "path": "models/kws", "transferId": str(transfer_id)}})
        await self.spring.send_file(transfer_id, body)
        return deploy_id, transfer_id

    async def test_hello_carries_token_serial_and_boards(self):
        hello = self.spring.of("hello")[0]
        self.assertEqual(self.spring.authorization, "Bearer secret")
        self.assertEqual(hello["data"]["piSerial"], "pi-test")
        self.assertEqual(hello["data"]["boards"], [{"serialCode": SERIAL, "usbSlot": SLOT}])
        self.assertEqual(hello["data"]["runningSessions"], [])
        self.assertTrue(hello["id"] and hello["ts"].endswith("Z"))

    async def test_deploy_runs_through_to_metrics_and_stop(self):
        await self._deploy()
        await self.spring.wait_for("metric", 2)
        self.assertEqual((self.board.installed, self.board.folder), (b"zip-bytes!", "models/kws"))
        self.assertEqual(self.spring.of("file_ack")[0]["data"]["ok"], True)
        steps = [(m["data"]["step"], m["data"]["state"]) for m in self.spring.of("deploy_progress")]
        self.assertEqual(steps, [("transfer", "done"), ("install", "started"), ("install", "done"), ("run", "started"), ("run", "done")])
        sample = self.spring.of("metric")[-1]["data"]["samples"][0]
        self.assertEqual((sample["fps"], sample["latencyMs"], sample["accuracyPct"], sample["cpuPct"]), (10.0, 100.0, 90.0, None))

        await self.spring.send("stop", {"sessionId": 7, "reason": "idle"})
        ended = (await self.spring.wait_for("session_ended"))[0]["data"]
        self.assertEqual((ended["sessionId"], ended["reason"], ended["error"]), (7, "idle", None))
        self.assertEqual((ended["summary"]["avgFps"], ended["summary"]["avgAccuracyPct"]), (10.0, 90.0))
        self.assertGreaterEqual(ended["summary"]["inferenceCount"], 2)

    async def test_install_failure_is_reported_and_ends_the_session(self):
        self.board.install_error = BoardFailure("INVALID_PACKAGE", "모델 패키지가 아닙니다.")
        await self._deploy()
        ended = (await self.spring.wait_for("session_ended"))[0]["data"]
        failed = self.spring.of("deploy_progress")[-1]["data"]
        self.assertEqual((failed["step"], failed["state"]), ("install", "failed"))
        self.assertIn("INVALID_PACKAGE", failed["message"])
        self.assertEqual(ended["reason"], "failed")
        self.assertEqual(self.spring.of("metric"), [])

    async def test_broken_file_gets_a_nack_and_the_resend_works(self):
        transfer_id = uuid.uuid4()
        await self.spring.send("deploy", {"sessionId": 8, "serialCode": SERIAL, "boardType": "mcu", "model": {"transferId": str(transfer_id)}})
        await self.spring.send_file(transfer_id, b"zip-bytes!", sha256="00")
        nack = (await self.spring.wait_for("file_ack"))[0]["data"]
        self.assertEqual((nack["ok"], nack["error"]), (False, "SHA256_MISMATCH"))
        await self.spring.send_file(transfer_id, b"zip-bytes!")
        self.assertTrue((await self.spring.wait_for("file_ack", 2))[1]["data"]["ok"])
        await self.spring.wait_for("metric")

    async def test_unknown_board_busy_board_unknown_session_unknown_type(self):
        missing = await self.spring.send("deploy", {"sessionId": 1, "serialCode": "NOPE", "model": {"transferId": str(uuid.uuid4())}})
        await self._deploy(session_id=2)
        await self.spring.wait_for("metric")
        busy = await self.spring.send("deploy", {"sessionId": 3, "serialCode": SERIAL, "model": {"transferId": str(uuid.uuid4())}})
        stop = await self.spring.send("stop", {"sessionId": 99, "reason": "normal"})
        odd = await self.spring.send("dance", {})
        errors = {m["replyTo"]: m["data"]["code"] for m in await self.spring.wait_for("error", 4)}
        self.assertEqual(errors, {missing: "BOARD_NOT_FOUND", busy: "BOARD_BUSY", stop: "SESSION_NOT_FOUND", odd: "UNKNOWN_TYPE"})

    async def test_unplugging_reports_detached_and_fails_the_session(self):
        await self._deploy()
        await self.spring.wait_for("metric")
        (self.by_id / SLOT).unlink()
        detached = (await self.spring.wait_for("board_detached"))[0]["data"]
        self.assertEqual(detached, {"serialCode": SERIAL, "reason": "unplugged"})
        ended = (await self.spring.wait_for("session_ended"))[0]["data"]
        self.assertEqual((ended["reason"], ended["error"]), ("failed", "보드가 뽑혔습니다."))
        (self.by_id / SLOT).touch()
        attached = (await self.spring.wait_for("board_attached"))[0]["data"]
        self.assertEqual(attached, {"serialCode": SERIAL, "usbSlot": SLOT})

    async def test_board_specs_are_announced_and_sent_again_in_hello(self):
        self.board.info = {"boardId": "stm32f469i_disco", "firmwareId": "tflm_runtime", "modelFormat": "BTF1", "modelRegionBytes": 1572864}
        attached = (await self.spring.wait_for("board_attached"))[0]["data"]
        self.assertEqual(attached, {"serialCode": SERIAL, "usbSlot": SLOT, "info": self.board.info})
        await self.spring.socket.close()
        hellos = await self.spring.wait_for("hello", 2)
        self.assertEqual(hellos[1]["data"]["boards"], [{"serialCode": SERIAL, "usbSlot": SLOT, "info": self.board.info}])

    async def test_board_with_a_session_is_not_asked_for_specs(self):
        await self._deploy()
        await self.spring.wait_for("metric")
        asked = self.board.described
        self.board.info = {"boardId": "nucleo_f446re"}
        await asyncio.sleep(0.2)
        # 세션이 보드 포트를 쓰는 동안 끼어들지 않는다
        self.assertEqual(self.board.described, asked)
        self.assertEqual(self.spring.of("board_attached"), [])
        await self.spring.send("stop", {"sessionId": 7, "reason": "normal"})
        await self.spring.wait_for("session_ended")
        attached = (await self.spring.wait_for("board_attached"))[0]["data"]
        self.assertEqual(attached["info"], {"boardId": "nucleo_f446re"})

    async def test_session_waiting_for_the_previous_write_says_why(self):
        self.board.gate = threading.Event()
        await self._deploy(session_id=7)
        await asyncio.to_thread(self.board.installing.wait, 5)
        await self.spring.send("stop", {"sessionId": 7, "reason": "normal"})
        await self._deploy(session_id=8)
        waiting = None
        for _ in range(200):
            waiting = next((m["data"] for m in self.spring.of("deploy_progress") if m["data"]["sessionId"] == 8), None)
            if waiting:
                break
            await asyncio.sleep(0.01)
        self.assertEqual((waiting["step"], waiting["state"]), ("transfer", "started"))
        self.assertIn("이전 작업을 마무리", waiting["message"])
        self.board.gate.set()
        await self.spring.wait_for("session_ended")
        await self.spring.wait_for("metric")

    async def test_reconnect_reports_the_running_session_again(self):
        await self._deploy()
        await self.spring.wait_for("metric")
        await self.spring.socket.close()
        hellos = await self.spring.wait_for("hello", 2)
        self.assertEqual(hellos[1]["data"]["runningSessions"], [{"sessionId": 7, "serialCode": SERIAL}])


class Esp32SessionTests(unittest.TestCase):
    def setUp(self) -> None:
        from app.board.esp32 import Esp32Board

        self.board = Esp32Board()

    def test_install_flashes_the_package_named_by_bori_yaml(self):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "model.zip"
            archive.write_bytes(_zip({"r-HEAD/bori.yaml": b"format: tflite-micro\nfirmware: out/model.bin\n", "r-HEAD/out/model.bin": b"BTF1-bytes"}))
            with patch("app.board.esp32.deploy_model", return_value={}) as flash:
                self.board.install(Path("/dev/null"), archive, Path(tmp))
            self.assertEqual(flash.call_args.args[1].read_bytes(), b"BTF1-bytes")

    def test_install_refuses_a_repository_without_a_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "model.zip"
            archive.write_bytes(_zip({"r-HEAD/readme.md": b""}))
            with self.assertRaises(BoardFailure) as caught:
                self.board.install(Path("/dev/null"), archive, Path(tmp))
            self.assertEqual(caught.exception.code, "INVALID_PACKAGE")

    def test_esp32_specs_fill_in_what_the_board_does_not_say(self):
        from unittest.mock import patch

        from app.board.esp32 import Esp32Board

        with patch("app.board.esp32.run_uart_command", return_value={"type": "info", "firmware_id": "tflm_runtime", "board": {"chip": "ESP32"}}):
            spec = Esp32Board().describe(Path("dev"))
        self.assertEqual(spec, {"boardId": "esp32", "chip": "ESP32", "firmwareId": "tflm_runtime", "modelFormat": "BTF1", "modelRegionBytes": 2097152})

    def test_sample_and_evaluate_turn_board_answers_into_metrics(self):
        from unittest.mock import patch

        from app.service.uart_exchange import UartBoardError

        inference = {"type": "inference", "latency_us": 154274, "label": "yes", "score": 0.99, "memory": {"heap_free": 100, "heap_total": 400}}
        with patch("app.board.esp32.run_uart_command", return_value=inference):
            sample = self.board.sample(Path("/dev/null"))
        self.assertEqual((sample["fps"], sample["latencyMs"], sample["memPct"]), (6.482, 154.274, 75.0))
        with patch("app.board.esp32.run_uart_command", return_value={"type": "eval", "accuracy": 0.9222}):
            self.assertEqual(self.board.evaluate(Path("/dev/null")), 92.22)
        with patch("app.board.esp32.run_uart_command", side_effect=UartBoardError("no_eval_samples", "없음")):
            self.assertIsNone(self.board.evaluate(Path("/dev/null")))
