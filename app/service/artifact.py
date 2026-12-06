import hashlib
import urllib.request
from pathlib import Path

DOWNLOAD_TIMEOUT_SECONDS = 30


CHUNK_BYTES = 64 * 1024


class ArtifactTooLarge(ValueError):
    """서버가 약속한 크기보다 많이 보냈다. 끝까지 받지 않고 멈춘다."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        super().__init__(f"{limit}B 를 넘게 보내서 받다가 멈췄습니다.")


def download_artifact(url: str, dest: Path, max_bytes: int | None = None) -> None:
    """max_bytes 를 주면 그보다 많이 오는 순간 ArtifactTooLarge 로 멈춘다. (타임아웃은 전체 크기를 막지 못한다)"""
    with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response, dest.open("wb") as output:
        received = 0
        while chunk := response.read(CHUNK_BYTES):
            received += len(chunk)
            if max_bytes is not None and received > max_bytes:
                raise ArtifactTooLarge(max_bytes)
            output.write(chunk)


def artifact_problem(path: Path, sha256: str, size: int) -> str | None:
    """받은 파일이 명령과 다르면 그 이유. 같으면 None."""
    data = path.read_bytes()
    if len(data) != size:
        return f"받은 파일은 {len(data)}B 인데 command 의 size 는 {size}B 입니다."
    actual = hashlib.sha256(data).hexdigest()
    if actual != sha256:
        return f"받은 파일의 sha256 은 {actual} 인데 command 는 {sha256} 입니다."
    return None

