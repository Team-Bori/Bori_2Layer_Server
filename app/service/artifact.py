import hashlib
import shutil
import urllib.request
from pathlib import Path

DOWNLOAD_TIMEOUT_SECONDS = 30


def download_artifact(url: str, dest: Path) -> None:
    with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response, dest.open("wb") as output:
        shutil.copyfileobj(response, output)


def artifact_problem(path: Path, sha256: str, size: int) -> str | None:
    """받은 파일이 명령과 다르면 그 이유. 같으면 None."""
    data = path.read_bytes()
    if len(data) != size:
        return f"받은 파일은 {len(data)}B 인데 command 의 size 는 {size}B 입니다."
    actual = hashlib.sha256(data).hexdigest()
    if actual != sha256:
        return f"받은 파일의 sha256 은 {actual} 인데 command 는 {sha256} 입니다."
    return None

