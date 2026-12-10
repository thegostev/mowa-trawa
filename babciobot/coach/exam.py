"""The exam countdown: pure arithmetic over a caller-supplied "now".

The clock is injected rather than read here, so a test can park on any day and mode runs
cannot disagree about which day it is. An unset exam date is a normal state, not an
error: everything behaves as if no countdown exists.
"""

from __future__ import annotations

from datetime import date, datetime


def days_left(now: datetime, exam_date: date | None) -> int | None:
    """Return whole calendar days from ``now`` to the exam.

    The time of day is ignored: today is 0 and tomorrow is 1 regardless of the hour. A
    past date returns a negative number instead of being clamped, so a caller can tell
    the exam has passed and choose whether to mention it.

    Args:
        now: The current instant, supplied by the caller (``Clock.now()`` or a test).
        exam_date: The exam date, or ``None`` when none is configured.

    Returns:
        Days until the exam (negative once it has passed), or ``None`` when unset.
    """
    if exam_date is None:
        return None
    return (exam_date - now.date()).days
