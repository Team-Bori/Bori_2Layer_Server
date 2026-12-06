from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from app.service.report import ReportReader


@dataclass(frozen=True)
class BoardJob:
    device: Path
    sha256: str
    size: int
    exec_info: dict[str, Any]
    file_path: Path
    usb_slot: str = ""


class BoardNotReady(Exception):
    def __init__(self, kind: str, step: str) -> None:
        self.kind = kind
        self.step = step
        super().__init__(kind)


class BoardFailure(Exception):
    """보드에 넣거나 실행하다 실패했다. code 는 BoriException 코드다."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


class FinalBoard(ABC):
    """단말 보드. 새 기종은 이 클래스를 상속하고 register 한다."""

    kind: ClassVar[str]

    @classmethod
    @abstractmethod
    def matches(cls, usb_slot: str) -> bool:
        """이 usbSlot 이름이 이 기종이면 True."""

    @abstractmethod
    def deliver(self, job: BoardJob) -> dict | None:
        """받은 파일을 이 보드 방식으로 넣고 실행한다.

        결과가 바로 나오면 report payload 를 돌려준다. 실패하면 BoardFailure 를 던진다.
        """

    def install(self, device: Path, archive: Path, workdir: Path, folder: str = "") -> None:
        """스프링이 보낸 저장소 zip 을 이 보드에 설치한다. folder 는 bori.yaml 이 있는 폴더다.

        실패하면 BoardFailure 를 던진다.
        """
        raise BoardNotReady(self.kind, "install")

    def sample(self, device: Path) -> dict:
        """한 번 실행해 지표를 잰다. {fps, latencyMs, memPct, line} 중 잴 수 있는 것만 채운다."""
        raise BoardNotReady(self.kind, "sample")

    def evaluate(self, device: Path) -> float | None:
        """정확도(%)를 잰다. 잴 수 없는 모델이면 None."""
        raise BoardNotReady(self.kind, "evaluate")

    def describe(self, device: Path) -> dict | None:
        """보드에 물어 알아낸 사양 (L1 규격 hello.boards[].info). 모르면 None.

        boardId, chip, firmwareId, modelFormat, modelRegionBytes 중 아는 것만 채운다.
        """
        return None

    def read_reports(self, reader: ReportReader, usb_slot: str, device: Path) -> list[dict]:
        return reader.read_board_reports(usb_slot, device)


_boards: list[type[FinalBoard]] = []


def register(board: type[FinalBoard]) -> None:
    if board not in _boards:
        _boards.append(board)


def unregister(board: type[FinalBoard]) -> None:
    _boards.remove(board)


def board_for(usb_slot: str) -> FinalBoard:
    for board in _boards:
        if board.matches(usb_slot):
            return board()
    from app.board.unspecified import UnspecifiedBoard

    return UnspecifiedBoard()
