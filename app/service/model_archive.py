"""스프링이 보낸 저장소 zip 에서 bori.yaml 을 읽고 보드에 넣을 파일을 꺼낸다."""

import posixpath
import re
import zipfile
from pathlib import Path

_FILE_KEYS = ("firmware", "model")


class ArchiveError(Exception):
    pass


def read_manifest(text: str) -> dict[str, str]:
    """bori.yaml 은 한 줄에 `키: 값` 하나인 평평한 파일이다."""
    manifest: dict[str, str] = {}
    for line in text.splitlines():
        line = line.split(" #", 1)[0].strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, value = line.split(":", 1)
        manifest[key.strip()] = value.strip().strip("'\"")
    return manifest


def _find_manifest(names: list[str], folder: str) -> str | None:
    """zip 최상위 폴더({repo}-{ref}/) 아래 <folder>/bori.yaml. zip 에 최상위 폴더가 없는 경우도 받는다."""
    inner = f"{re.escape(folder)}/" if folder else ""
    pattern = re.compile(rf"^(?:[^/]+/)?{inner}bori\.ya?ml$")
    return next((name for name in sorted(names, key=len) if pattern.match(name)), None)


def extract_board_file(archive: Path, dest: Path, max_bytes: int, folder: str = "") -> dict[str, str]:
    """<folder>/bori.yaml 의 firmware(없으면 model)가 가리키는 파일을 dest 에 쓴다. manifest 를 돌려준다.

    folder 는 deploy.model.path 다. bori.yaml 안의 경로는 그 파일이 있는 폴더 기준이다.
    """
    folder = posixpath.normpath(folder.strip().strip("/")) if folder.strip().strip("/") else ""
    if folder.startswith(".."):
        raise ArchiveError(f"모델 폴더 경로 '{folder}' 가 저장소 밖을 가리킵니다.")
    where = f"'{folder}' 폴더" if folder else "저장소 최상위"
    try:
        with zipfile.ZipFile(archive) as bundle:
            names = bundle.namelist()
            manifest_name = _find_manifest(names, folder)
            if manifest_name is None:
                raise ArchiveError(f"{where}에 bori.yaml 이 없습니다.")
            manifest = read_manifest(bundle.read(manifest_name).decode("utf-8", errors="replace"))
            relative = next((manifest[key] for key in _FILE_KEYS if manifest.get(key)), None)
            if relative is None:
                raise ArchiveError("bori.yaml 에 firmware 항목이 없습니다. 보드에 올릴 모델 패키지 경로를 적어 주세요.")
            manifest_dir = posixpath.dirname(manifest_name)
            root = manifest_dir[: len(manifest_dir) - len(folder)].rstrip("/") if folder else manifest_dir
            member = posixpath.normpath(posixpath.join(manifest_dir, relative))
            # 저장소 밖을 가리키는 경로는 받지 않는다
            if member.startswith(("..", "/")) or (root and not member.startswith(root + "/")):
                raise ArchiveError(f"bori.yaml 의 경로 '{relative}' 가 저장소 밖을 가리킵니다.")
            if member not in names:
                raise ArchiveError(f"bori.yaml 이 가리키는 파일 '{relative}' 이 저장소에 없습니다.")
            if bundle.getinfo(member).file_size > max_bytes:
                raise ArchiveError(f"'{relative}' 이 보드 모델 칸({max_bytes // 1024}KB)보다 큽니다.")
            dest.write_bytes(bundle.read(member))
            return manifest
    except zipfile.BadZipFile as error:
        raise ArchiveError("받은 파일이 올바른 zip 이 아닙니다.") from error
