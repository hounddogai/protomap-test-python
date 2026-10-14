"""Scheduled analysis baselines: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ScheduledAnalysisBaselineStatus(StrEnum):
    """Where a scheduled analysis baseline is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledAnalysisBaseline:
    """The record of a scheduled analysis baseline and its current status."""

    code: str
    label: str
    segment: str
    schema_version: int
    approved: bool
    phone: str
    maximum: float
    discount: float
    status: ScheduledAnalysisBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledAnalysisBaselineStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledAnalysisBaselineStatus) -> bool:
        match self.status:
            case ScheduledAnalysisBaselineStatus.REQUESTED:
                match next_:
                    case ScheduledAnalysisBaselineStatus.REVOKED:
                        return True
                return False
            case ScheduledAnalysisBaselineStatus.GRANTED:
                match next_:
                    case ScheduledAnalysisBaselineStatus.REVOKED | ScheduledAnalysisBaselineStatus.EXPIRED:
                        return True
                return False
            case ScheduledAnalysisBaselineStatus.REVOKED:
                match next_:
                    case ScheduledAnalysisBaselineStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledAnalysisBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled analysis baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_exposure(self) -> float:
        return round(self.discount * self.maximum, 2)

    def copy(self) -> ScheduledAnalysisBaseline:
        return ScheduledAnalysisBaseline(
            code=self.code,
            label=self.label,
            segment=self.segment,
            schema_version=self.schema_version,
            approved=self.approved,
            phone=self.phone,
            maximum=self.maximum,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_scheduled_analysis_baseline(code: str, label: str) -> ScheduledAnalysisBaseline:
    """Starts a scheduled analysis baseline in status requested."""
    return ScheduledAnalysisBaseline(
        code=code,
        label=label,
        segment="",
        schema_version=0,
        approved=False,
        phone="",
        maximum=0.0,
        discount=0.0,
        status=ScheduledAnalysisBaselineStatus.REQUESTED,
    )


class ScheduledAnalysisBaselineRule(Protocol):
    """A rule a scheduled analysis baseline must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledAnalysisBaseline) -> list[str]: ...


@dataclass
class ScheduledAnalysisBaselineLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledAnalysisBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledAnalysisBaselineSegmentLengthRule:
    max_length: int

    def check(self, item: ScheduledAnalysisBaseline) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledAnalysisBaselineDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledAnalysisBaseline) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class ScheduledAnalysisBaselineValidator:
    """Runs every rule of a scheduled analysis baseline."""

    rules: list[ScheduledAnalysisBaselineRule]

    def validate(self, item: ScheduledAnalysisBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledAnalysisBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledAnalysisBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_analysis_baseline_validator() -> ScheduledAnalysisBaselineValidator:
    return ScheduledAnalysisBaselineValidator(
        rules=[ScheduledAnalysisBaselineLabelLengthRule(max_length=16), ScheduledAnalysisBaselineSegmentLengthRule(max_length=1000), ScheduledAnalysisBaselineDiscountRangeRule(min=5.4, max=2618.6)],
    )


class ScheduledAnalysisBaselineStore(Protocol):
    """Keeps scheduled analysis baselines by code."""

    def find(self, code: str) -> ScheduledAnalysisBaseline | None: ...

    def save(self, item: ScheduledAnalysisBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledAnalysisBaseline]: ...


@dataclass
class MemoryScheduledAnalysisBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledAnalysisBaseline]
    order: list[str]

    def find(self, code: str) -> ScheduledAnalysisBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledAnalysisBaseline) -> None:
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

    def list(self) -> list[ScheduledAnalysisBaseline]:
        out: list[ScheduledAnalysisBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_analysis_baseline_store() -> ScheduledAnalysisBaselineStore:
    return MemoryScheduledAnalysisBaselineStore(items={}, order=[])


@dataclass
class CachedScheduledAnalysisBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledAnalysisBaselineStore
    entries: dict[str, ScheduledAnalysisBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledAnalysisBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledAnalysisBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledAnalysisBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledAnalysisBaseline]:
        return self.inner.list()


def new_cached_scheduled_analysis_baseline_store(
    inner: MemoryScheduledAnalysisBaselineStore,
    ttl: int,
    clock: Clock,
) -> ScheduledAnalysisBaselineStore:
    return CachedScheduledAnalysisBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledAnalysisBaselineQuery:
    """Selects scheduled analysis baselines. Empty fields match all."""

    segment: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledAnalysisBaseline) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledAnalysisBaseline]) -> list[ScheduledAnalysisBaseline]:
        matched: list[ScheduledAnalysisBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_analysis_baselines(
    store: ScheduledAnalysisBaselineStore,
    query: ScheduledAnalysisBaselineQuery,
) -> list[ScheduledAnalysisBaseline]:
    return query.apply(store.list())


@dataclass
class ScheduledAnalysisBaselineView:
    """How screens and exports show a scheduled analysis baseline."""

    code_text: str
    label: str
    segment_text: str
    schema_version: str
    approved: str
    phone: str
    maximum: str
    discount_text: str
    status_label: str


def to_scheduled_analysis_baseline_view(item: ScheduledAnalysisBaseline) -> ScheduledAnalysisBaselineView:
    return ScheduledAnalysisBaselineView(
        code_text=item.code,
        label=item.label,
        segment_text=item.segment,
        schema_version=str(item.schema_version),
        approved=f"{item.approved}",
        phone=truncate(item.phone, 64),
        maximum=format(item.maximum, ".2f"),
        discount_text=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_analysis_baseline_views(
    items: list[ScheduledAnalysisBaseline],
) -> list[ScheduledAnalysisBaselineView]:
    views: list[ScheduledAnalysisBaselineView] = []
    for item in items:
        views.append(to_scheduled_analysis_baseline_view(item))
    return views


def sum_scheduled_analysis_baseline_view(view: ScheduledAnalysisBaselineView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_maximum = float(view.maximum)
    parsed_discount = float(view.discount_text)
    return float(parsed_schema_version) + parsed_maximum + parsed_discount


@dataclass
class ScheduledAnalysisBaselineWorkflow:
    """Moves scheduled analysis baselines through their life cycle and keeps a journal of what it did."""

    store: ScheduledAnalysisBaselineStore
    validator: ScheduledAnalysisBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled analysis baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledAnalysisBaselineStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled analysis baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledAnalysisBaselineStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_analysis_baseline_workflow(
    store: ScheduledAnalysisBaselineStore,
    clock: Clock,
) -> ScheduledAnalysisBaselineWorkflow:
    return ScheduledAnalysisBaselineWorkflow(
        store=store,
        validator=default_scheduled_analysis_baseline_validator(),
        clock=clock,
        journal=[],
    )


def classify_scheduled_analysis_baseline(score: float) -> str:
    """Names the band a scheduled analysis baseline score falls in."""
    if score < 50.9:
        return "elevated"
    if score < 59.6:
        return "critical"
    if score < 77.1:
        return "watch"
    if score < 86.1:
        return "minimal"
    return "low"


def scheduled_analysis_baseline_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
