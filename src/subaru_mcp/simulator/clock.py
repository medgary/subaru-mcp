import math


def finite_number(value: float) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


class VirtualClock:
    def __init__(self) -> None:
        self._now = 0.0

    @property
    def now(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        if not finite_number(seconds) or seconds < 0:
            raise ValueError("Invalid time increment")
        updated = self._now + seconds
        if not math.isfinite(updated):
            raise ValueError("Virtual time overflow")
        self._now = updated

    def reset(self) -> None:
        self._now = 0.0
