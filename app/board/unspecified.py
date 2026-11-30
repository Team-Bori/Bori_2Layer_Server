from app.board.final_board import BoardJob, FinalBoard
from app.service.usb_link import send_to_board


class UnspecifiedBoard(FinalBoard):
    """기종이 등록되지 않은 칸. 헤더와 파일 바이트를 그대로 쓴다."""

    kind = "unspecified"

    @classmethod
    def matches(cls, usb_slot: str) -> bool:
        return False

    def deliver(self, job: BoardJob) -> None:
        send_to_board(job.device, job.sha256, job.size, job.exec_info, job.file_path)
