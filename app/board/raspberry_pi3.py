from app.board.final_board import BoardJob, BoardNotReady, FinalBoard, register


class RaspberryPi3Board(FinalBoard):
    """파일을 파이 3으로 넘기고, 그 보드의 프로세스가 실행한다."""

    kind = "raspberry_pi3"

    @classmethod
    def matches(cls, usb_slot: str) -> bool:
        name = usb_slot.lower()
        return "raspberry" in name or "rpi3" in name

    def deliver(self, job: BoardJob) -> None:
        self.copy_artifact(job)
        self.start(job)

    def copy_artifact(self, job: BoardJob) -> None:
        """경량 가중치 또는 사용자가 올린 파일을 파이 3으로 넘긴다."""
        raise BoardNotReady(self.kind, "copy_artifact")

    def start(self, job: BoardJob) -> None:
        """파이 3에서 그 파일을 실행한다."""
        raise BoardNotReady(self.kind, "start")


register(RaspberryPi3Board)
