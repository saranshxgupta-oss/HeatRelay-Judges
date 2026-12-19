"""Display-only formatting for the original single-day demo."""

def clock(minutes: int) -> str:
    hours, minute = divmod(minutes, 60)
    return f"{hours:02d}:{minute:02d}"


def volume(litres: int) -> str:
    return f"{litres:,} L"
