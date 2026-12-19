"""Validated, session-local display choices. No scientific state."""

from dataclasses import dataclass, replace

from .navigation import PAGES

MACHINES = ("A", "C", "B", "D")


@dataclass(frozen=True)
class View:
    page: str = "Factory"
    machine: str = "A"

    def select(self, event: object) -> "View":
        if isinstance(event, str):
            if event in PAGES or event == "Lab":
                return replace(self, page=event)
            if event in MACHINES:
                return replace(self, machine=event)
        return self
