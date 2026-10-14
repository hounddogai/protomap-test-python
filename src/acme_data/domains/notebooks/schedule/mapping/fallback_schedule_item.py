"""Fallback schedule items: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.request.notebook_template import notebook_template_weight
from acme_data.domains.notebooks.notebook.request.strict_notebook_request import StrictNotebookRequest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackScheduleItemStatus(StrEnum):
    """Where a fallback schedule item is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackScheduleItem:
    """A fallback schedule item as the schedule team keeps it."""

    code: str
    label: str
    contact_email: str
    model_id: str
    score: float
    status: FallbackScheduleItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackScheduleItemStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackScheduleItemStatus) -> bool:
        match self.status:
            case FallbackScheduleItemStatus.CREATED:
                return next_ == FallbackScheduleItemStatus.PUBLISHED
            case FallbackScheduleItemStatus.VALIDATED:
                match next_:
                    case FallbackScheduleItemStatus.PUBLISHED:
                        return True
                return False
            case FallbackScheduleItemStatus.PUBLISHED:
                match next_:
                    case FallbackScheduleItemStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackScheduleItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback schedule item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback schedule item'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> FallbackScheduleItem:
        return FallbackScheduleItem(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            model_id=self.model_id,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_schedule_item(code: str, label: str) -> FallbackScheduleItem:
    """Starts a fallback schedule item in status created."""
    return FallbackScheduleItem(
        code=code,
        label=label,
        contact_email="",
        model_id="",
        score=0.0,
        status=FallbackScheduleItemStatus.CREATED,
    )


class FallbackScheduleItemRule(Protocol):
    """A rule a fallback schedule item must pass. Check returns its problems, or none."""

    def check(self, item: FallbackScheduleItem) -> list[str]: ...


@dataclass
class FallbackScheduleItemCodePrefixRule:
    prefix: str

    def check(self, item: FallbackScheduleItem) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackScheduleItemContactEmailLengthRule:
    max_length: int

    def check(self, item: FallbackScheduleItem) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackScheduleItemRequiredContactEmailRule:
    message: str

    def check(self, item: FallbackScheduleItem) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackScheduleItemValidator:
    """Runs every rule of a fallback schedule item."""

    rules: list[FallbackScheduleItemRule]

    def validate(self, item: FallbackScheduleItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackScheduleItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackScheduleItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_schedule_item_validator() -> FallbackScheduleItemValidator:
    return FallbackScheduleItemValidator(
        rules=[FallbackScheduleItemCodePrefixRule(prefix="REF"), FallbackScheduleItemContactEmailLengthRule(max_length=255), FallbackScheduleItemRequiredContactEmailRule(message="fallback schedule item needs an entry")],
    )


class FallbackScheduleItemModifier(Protocol):
    """One step of the fallback schedule item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackScheduleItem, value: float) -> float: ...


@dataclass
class CapFallbackScheduleItemAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackScheduleItem, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedFallbackScheduleItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackScheduleItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackScheduleItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackScheduleItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackScheduleItemEngine:
    """Runs the fallback schedule item steps in order and keeps a trace of each."""

    steps: list[FallbackScheduleItemModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackScheduleItem) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackScheduleItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_schedule_item_engine(flags: Registry) -> FallbackScheduleItemEngine:
    return FallbackScheduleItemEngine(
        steps=[CapFallbackScheduleItemAdjuster(cap=37123.0), FlaggedFallbackScheduleItemAdjuster(flags=flags, flag="fallback-schedule-item-lenient", percent=9.2), RoundingFallbackScheduleItemAdjuster(step=1.0)],
        trace=[],
        floor=3.6,
        ceiling=42210.0,
    )


@dataclass
class FallbackScheduleItemReport:
    """Totals of fallback schedule items by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_fallback_schedule_item_report(
    title: str,
    items: list[FallbackScheduleItem],
    clock: Clock,
) -> FallbackScheduleItemReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return FallbackScheduleItemReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_fallback_schedule_item_code(code: str) -> str:
    """Puts a fallback schedule item code in its canonical FSI- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FSI-"):
        return clean
    return f"FSI-{clean.replace(' ', '-')}"


def fallback_schedule_item_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_fallback_schedule_item_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_strict_notebook_requests_for_item(items: list[StrictNotebookRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_fallback_schedule_items_from_request(items: list[StrictNotebookRequest]) -> list[FallbackScheduleItem]:
    out: list[FallbackScheduleItem] = []
    for item in items:
        derived = new_fallback_schedule_item(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def assign_fallback_schedule_item(item: FallbackScheduleItem) -> float:
    return notebook_template_weight(6, True)
