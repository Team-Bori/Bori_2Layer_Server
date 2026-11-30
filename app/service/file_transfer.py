"""스프링이 바이너리 조각으로 보내는 파일을 이어 붙이고 검증한다."""

import hashlib
import uuid
from pathlib import Path

FRAME_HEADER_BYTES = 20  # transferId 16 + seq 4


def split_frame(frame: bytes) -> tuple[str, int, bytes] | None:
    if len(frame) < FRAME_HEADER_BYTES:
        return None
    transfer_id = str(uuid.UUID(bytes=frame[:16]))
    seq = int.from_bytes(frame[16:20], "big")
    return transfer_id, seq, frame[FRAME_HEADER_BYTES:]


class FileTransfer:
    def __init__(self, path: Path, size: int, sha256: str, chunk_count: int | None, max_bytes: int) -> None:
        self.path = path
        self._size = size
        self._sha256 = sha256.lower()
        self._chunk_count = chunk_count
        self._max_bytes = max_bytes
        self._next_seq = 0
        self._received = 0
        self._missing = False
        self._too_big = size > max_bytes
        self._hash = hashlib.sha256()
        self._file = path.open("wb")

    def add(self, seq: int, payload: bytes) -> None:
        if self._missing or self._too_big:
            return
        if seq != self._next_seq:
            self._missing = True
            return
        if self._received + len(payload) > self._max_bytes:
            self._too_big = True
            return
        self._file.write(payload)
        self._hash.update(payload)
        self._received += len(payload)
        self._next_seq += 1

    def finish(self) -> str | None:
        """문제가 없으면 None, 있으면 file_ack 의 error 코드."""
        self._file.close()
        if self._too_big:
            return "DISK_FULL"
        if self._missing or (self._chunk_count is not None and self._next_seq != self._chunk_count):
            return "MISSING_CHUNK"
        if self._received != self._size:
            return "SIZE_MISMATCH"
        if self._hash.hexdigest() != self._sha256:
            return "SHA256_MISMATCH"
        return None

    def discard(self) -> None:
        self._file.close()
        self.path.unlink(missing_ok=True)
