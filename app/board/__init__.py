import app.board.esp32  # 등록
import app.board.raspberry_pi3  # 등록
import app.board.stm32  # 등록
from app.board.final_board import (
    BoardFailure,
    BoardJob,
    BoardNotReady,
    FinalBoard,
    board_for,
    register,
    unregister,
)

__all__ = [
    "BoardFailure",
    "BoardJob",
    "BoardNotReady",
    "FinalBoard",
    "board_for",
    "register",
    "unregister",
]
