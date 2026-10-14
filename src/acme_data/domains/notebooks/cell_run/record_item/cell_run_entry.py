"""Cell run entries: the record, its calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CellRunEntryStatus(StrEnum):
    """Where a cell run entry is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CellRunEntry:
    """One cell run entry, with what the planners need to act on it."""

    code: str
    title: str
    visible: bool
    reviewer: str
    tags: list[str]
    revision: int
    status: CellRunEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunEntryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CellRunEntryStatus) -> bool:
        match self.status:
            case CellRunEntryStatus.NEW:
                match next_:
                    case CellRunEntryStatus.QUEUED | CellRunEntryStatus.DONE:
                        return True
                return False
            case CellRunEntryStatus.QUEUED:
                return next_ == CellRunEntryStatus.DONE
            case CellRunEntryStatus.RUNNING:
                match next_:
                    case CellRunEntryStatus.FAILED:
                        return True
                return False
            case CellRunEntryStatus.DONE:
                return next_ == CellRunEntryStatus.FAILED
        return False

    def move_to(self, next_: CellRunEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> CellRunEntry:
        return CellRunEntry(
            code=self.code,
            title=self.title,
            visible=self.visible,
            reviewer=self.reviewer,
            tags=self.tags,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_cell_run_entry(code: str, title: str) -> CellRunEntry:
    """Starts a cell run entry in status new."""
    return CellRunEntry(
        code=code,
        title=title,
        visible=False,
        reviewer="",
        tags=[],
        revision=0,
        status=CellRunEntryStatus.NEW,
    )


class CellRunEntryModifier(Protocol):
    """One step of the cell run entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunEntry, value: float) -> float: ...


@dataclass
class CellRunEntryRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: CellRunEntry, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class FlaggedCellRunEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CellRunEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCellRunEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CellRunEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingCellRunEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CellRunEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentCellRunEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CellRunEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleCellRunEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CellRunEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CellRunEntryEngine:
    """Runs the cell run entry steps in order and keeps a trace of each."""

    steps: list[CellRunEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CellRunEntry) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CellRunEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cell_run_entry_engine(flags: Registry) -> CellRunEntryEngine:
    return CellRunEntryEngine(
        steps=[CellRunEntryRevisionOffsetAdjuster(weight=0.95), FlaggedCellRunEntryAdjuster(flags=flags, flag="cell-run-entry-batched", percent=-1.2), CapCellRunEntryAdjuster(cap=11592.0), RoundingCellRunEntryAdjuster(step=5.0), PercentCellRunEntryAdjuster(percent=2.5), TitleCellRunEntryAdjuster(factors={"online": 0.76, "east": 0.96, "retail": 1.02})],
        trace=[],
        floor=0.2,
        ceiling=55689.2,
    )


def cell_run_entry_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_cell_run_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_cell_run_entry_code(code: str) -> str:
    """Puts a cell run entry code in its canonical CRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRE-"):
        return clean
    return f"CRE-{clean.replace(' ', '-')}"
