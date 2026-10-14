"""Strict schedule records: the record, its calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class StrictScheduleRecordStatus(StrEnum):
    """Where a strict schedule record is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictScheduleRecord:
    """A strict schedule record. Its code is unique within a tenant."""

    code: str
    name: str
    label: str
    discount: float
    quantity: int
    archived: bool
    limit: int
    weight: float
    dataset_id: str
    revision: int
    status: StrictScheduleRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictScheduleRecordStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictScheduleRecordStatus) -> bool:
        match self.status:
            case StrictScheduleRecordStatus.OPEN:
                match next_:
                    case StrictScheduleRecordStatus.IN_REVIEW | StrictScheduleRecordStatus.RESOLVED:
                        return True
                return False
            case StrictScheduleRecordStatus.IN_REVIEW:
                match next_:
                    case StrictScheduleRecordStatus.RESOLVED | StrictScheduleRecordStatus.ARCHIVED:
                        return True
                return False
            case StrictScheduleRecordStatus.RESOLVED:
                match next_:
                    case StrictScheduleRecordStatus.REOPENED:
                        return True
                return False
            case StrictScheduleRecordStatus.REOPENED:
                match next_:
                    case StrictScheduleRecordStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictScheduleRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict schedule record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_load(self) -> float:
        return round(self.discount + float(self.limit), 2)

    def copy(self) -> StrictScheduleRecord:
        return StrictScheduleRecord(
            code=self.code,
            name=self.name,
            label=self.label,
            discount=self.discount,
            quantity=self.quantity,
            archived=self.archived,
            limit=self.limit,
            weight=self.weight,
            dataset_id=self.dataset_id,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_schedule_record(code: str, name: str) -> StrictScheduleRecord:
    """Starts a strict schedule record in status open."""
    return StrictScheduleRecord(
        code=code,
        name=name,
        label="",
        discount=0.0,
        quantity=0,
        archived=False,
        limit=0,
        weight=0.0,
        dataset_id="",
        revision=0,
        status=StrictScheduleRecordStatus.OPEN,
    )


class StrictScheduleRecordAdjuster(Protocol):
    """One step of the strict schedule record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictScheduleRecord, value: float) -> float: ...


@dataclass
class MinimumStrictScheduleRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictScheduleRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StrictScheduleRecordRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: StrictScheduleRecord, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class PercentStrictScheduleRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictScheduleRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameStrictScheduleRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: StrictScheduleRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictScheduleRecordEngine:
    """Runs the strict schedule record steps in order and keeps a trace of each."""

    steps: list[StrictScheduleRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictScheduleRecord) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictScheduleRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_schedule_record_engine() -> StrictScheduleRecordEngine:
    return StrictScheduleRecordEngine(
        steps=[MinimumStrictScheduleRecordAdjuster(minimum=17.3), StrictScheduleRecordRevisionOffsetAdjuster(weight=1.96), PercentStrictScheduleRecordAdjuster(percent=1.8), NameStrictScheduleRecordAdjuster(factors={"online": 1.37})],
        trace=[],
        floor=2.2,
        ceiling=44371.3,
    )


@dataclass
class StrictScheduleRecordView:
    """How screens and exports show a strict schedule record."""

    code: str
    name: str
    label: str
    discount: str
    quantity_text: str
    archived: str
    limit_text: str
    weight: str
    dataset_id: str
    revision: str
    status_label: str


def to_strict_schedule_record_view(item: StrictScheduleRecord) -> StrictScheduleRecordView:
    return StrictScheduleRecordView(
        code=item.code,
        name=truncate(item.name, 120),
        label=item.label,
        discount=format(item.discount, ".2f"),
        quantity_text=str(item.quantity),
        archived=f"{item.archived}",
        limit_text=str(item.limit),
        weight=format(item.weight, ".2f"),
        dataset_id=item.dataset_id,
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_strict_schedule_record_views(items: list[StrictScheduleRecord]) -> list[StrictScheduleRecordView]:
    views: list[StrictScheduleRecordView] = []
    for item in items:
        views.append(to_strict_schedule_record_view(item))
    return views


def sum_strict_schedule_record_view(view: StrictScheduleRecordView) -> float:
    parsed_discount = float(view.discount)
    parsed_quantity = int(view.quantity_text)
    parsed_limit = int(view.limit_text)
    return parsed_discount + float(parsed_quantity) + float(parsed_limit)


def normalize_strict_schedule_record_code(code: str) -> str:
    """Puts a strict schedule record code in its canonical SSR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSR-"):
        return clean
    return f"SSR-{clean.replace(' ', '-')}"


def strict_schedule_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
