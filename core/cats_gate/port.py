"""What the gate to the cats can answer besides a result. `say` is for the owner."""
from __future__ import annotations


class CatsError(RuntimeError):
    say = "Не получилось с котами."

    def __init__(self, code: str = "") -> None:
        super().__init__(code or self.say)


class CatsMoving(CatsError):
    say = "Коты переезжают: пришли это ещё раз через несколько минут."


class CatsMoved(CatsError):
    say = "Коты переехали в приложение котов: это делается там."


class CatsUnavailable(CatsError):
    """No answer. Never read as «there is nothing». `sent`: a write may have arrived."""

    say = "Приложение котов сейчас не отвечает."

    def __init__(self, code: str = "", *, sent: bool = False) -> None:
        super().__init__(code)
        self.sent = sent
