"""Schedule reviews: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.snapshot.legacy_cell_run_plan import classify_legacy_cell_run_plan
from acme_data.domains.notebooks.cell_run.snapshot.regional_cell_run_forecast import RegionalCellRunForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ScheduleReviewStatus(StrEnum):
    """Where a schedule review is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduleReview:
    """The record of a schedule review and its current status."""

    code: str
    name: str
    reviewer: str
    sequence: int
    freshness_hours: int
    partition: str
    status: ScheduleReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleReviewStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduleReviewStatus) -> bool:
        match self.status:
            case ScheduleReviewStatus.PROPOSED:
                return next_ == ScheduleReviewStatus.APPROVED or next_ == ScheduleReviewStatus.REJECTED
            case ScheduleReviewStatus.APPROVED:
                return next_ == ScheduleReviewStatus.WITHDRAWN
            case ScheduleReviewStatus.REJECTED:
                return next_ == ScheduleReviewStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduleReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'schedule review'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.freshness_hours) * float(self.sequence), 2)

    def copy(self) -> ScheduleReview:
        return ScheduleReview(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            sequence=self.sequence,
            freshness_hours=self.freshness_hours,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_schedule_review(code: str, name: str) -> ScheduleReview:
    """Starts a schedule review in status proposed."""
    return ScheduleReview(
        code=code,
        name=name,
        reviewer="",
        sequence=0,
        freshness_hours=0,
        partition="",
        status=ScheduleReviewStatus.PROPOSED,
    )


class ScheduleReviewRule(Protocol):
    """A rule a schedule review must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleReview) -> list[str]: ...


@dataclass
class ScheduleReviewRequiredCodeRule:
    message: str

    def check(self, item: ScheduleReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleReviewRequiredReviewerRule:
    message: str

    def check(self, item: ScheduleReview) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleReviewRequiredNameRule:
    message: str

    def check(self, item: ScheduleReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleReviewCodePrefixRule:
    prefix: str

    def check(self, item: ScheduleReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduleReviewValidator:
    """Runs every rule of a schedule review."""

    rules: list[ScheduleReviewRule]

    def validate(self, item: ScheduleReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduleReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_review_validator() -> ScheduleReviewValidator:
    return ScheduleReviewValidator(
        rules=[ScheduleReviewRequiredCodeRule(message="schedule review needs a value"), ScheduleReviewRequiredReviewerRule(message="schedule review needs a value"), ScheduleReviewRequiredNameRule(message="schedule review needs this field"), ScheduleReviewCodePrefixRule(prefix="OPS")],
    )


class ScheduleReviewStore(Protocol):
    """Keeps schedule reviews by code."""

    def find(self, code: str) -> ScheduleReview | None: ...

    def save(self, item: ScheduleReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleReview]: ...


@dataclass
class MemoryScheduleReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleReview]
    order: list[str]

    def find(self, code: str) -> ScheduleReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleReview) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[ScheduleReview]:
        out: list[ScheduleReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_review_store() -> ScheduleReviewStore:
    return MemoryScheduleReviewStore(items={}, order=[])


@dataclass
class CachedScheduleReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleReviewStore
    entries: dict[str, ScheduleReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleReview]:
        return self.inner.list()


def new_cached_schedule_review_store(
    inner: MemoryScheduleReviewStore,
    ttl: int,
    clock: Clock,
) -> ScheduleReviewStore:
    return CachedScheduleReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleReviewQuery:
    """Selects schedule reviews. Empty fields match all."""

    name: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleReview) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleReview]) -> list[ScheduleReview]:
        matched: list[ScheduleReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_reviews(store: ScheduleReviewStore, query: ScheduleReviewQuery) -> list[ScheduleReview]:
    return query.apply(store.list())


class ScheduleReviewStep(Protocol):
    """One step of the schedule review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleReview, value: float) -> float: ...


@dataclass
class RoundingScheduleReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduleReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentScheduleReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduleReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedScheduleReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduleReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameScheduleReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ScheduleReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduleReviewEngine:
    """Runs the schedule review steps in order and keeps a trace of each."""

    steps: list[ScheduleReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduleReview) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[ScheduleReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_schedule_review_engine(flags: Registry) -> ScheduleReviewEngine:
    return ScheduleReviewEngine(
        steps=[RoundingScheduleReviewAdjuster(step=0.5), PercentScheduleReviewAdjuster(percent=-8.3), FlaggedScheduleReviewAdjuster(flags=flags, flag="schedule-review-strict", percent=-5.4), NameScheduleReviewAdjuster(factors={"south": 0.94, "central": 0.7})],
        trace=[],
        floor=1.2,
        ceiling=89317.6,
    )


@dataclass
class ScheduleReviewView:
    """How screens and exports show a schedule review."""

    code_text: str
    name: str
    reviewer: str
    sequence: str
    freshness_hours: str
    partition_text: str
    status_label: str


def to_schedule_review_view(item: ScheduleReview) -> ScheduleReviewView:
    return ScheduleReviewView(
        code_text=item.code,
        name=truncate(item.name, 64),
        reviewer=truncate(item.reviewer, 64),
        sequence=str(item.sequence),
        freshness_hours=str(item.freshness_hours),
        partition_text=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_schedule_review_views(items: list[ScheduleReview]) -> list[ScheduleReviewView]:
    views: list[ScheduleReviewView] = []
    for item in items:
        views.append(to_schedule_review_view(item))
    return views


def sum_schedule_review_view(view: ScheduleReviewView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_sequence) + float(parsed_freshness_hours)


def schedule_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87633.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87633.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_schedule_review_code(code: str) -> str:
    """Puts a schedule review code in its canonical SR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SR-"):
        return clean
    return f"SR-{clean.replace(' ', '-')}"


def schedule_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def merge_schedule_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_regional_cell_run_forecasts_for_review(items: list[RegionalCellRunForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_schedule_reviews_from_forecast(items: list[RegionalCellRunForecast]) -> list[ScheduleReview]:
    out: list[ScheduleReview] = []
    for item in items:
        derived = new_schedule_review(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_schedule_review(item: ScheduleReview) -> str:
    return classify_legacy_cell_run_plan(item.weighted_load())
