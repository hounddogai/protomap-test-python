"""Scheduled export bundles: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledExportBundleStatus(StrEnum):
    """Where a scheduled export bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledExportBundle:
    """One scheduled export bundle, with what the planners need to act on it."""

    code: str
    label: str
    ratio: float
    column: str
    starts_at: int
    weight: float
    status: ScheduledExportBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledExportBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledExportBundleStatus) -> bool:
        match self.status:
            case ScheduledExportBundleStatus.REQUESTED:
                return next_ == ScheduledExportBundleStatus.REVOKED or next_ == ScheduledExportBundleStatus.EXPIRED
            case ScheduledExportBundleStatus.GRANTED:
                return next_ == ScheduledExportBundleStatus.REVOKED or next_ == ScheduledExportBundleStatus.EXPIRED
            case ScheduledExportBundleStatus.REVOKED:
                match next_:
                    case ScheduledExportBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledExportBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled export bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'scheduled export bundle'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.weight - self.ratio, 2)

    def copy(self) -> ScheduledExportBundle:
        return ScheduledExportBundle(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            column=self.column,
            starts_at=self.starts_at,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_export_bundle(code: str, label: str) -> ScheduledExportBundle:
    """Starts a scheduled export bundle in status requested."""
    return ScheduledExportBundle(
        code=code,
        label=label,
        ratio=0.0,
        column="",
        starts_at=0,
        weight=0.0,
        status=ScheduledExportBundleStatus.REQUESTED,
    )


class ScheduledExportBundleRule(Protocol):
    """A rule a scheduled export bundle must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledExportBundle) -> list[str]: ...


@dataclass
class ScheduledExportBundleColumnLengthRule:
    max_length: int

    def check(self, item: ScheduledExportBundle) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledExportBundleLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledExportBundle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledExportBundleRequiredColumnRule:
    message: str

    def check(self, item: ScheduledExportBundle) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExportBundleValidator:
    """Runs every rule of a scheduled export bundle."""

    rules: list[ScheduledExportBundleRule]

    def validate(self, item: ScheduledExportBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledExportBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledExportBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_export_bundle_validator() -> ScheduledExportBundleValidator:
    return ScheduledExportBundleValidator(
        rules=[ScheduledExportBundleColumnLengthRule(max_length=16), ScheduledExportBundleLabelLengthRule(max_length=80), ScheduledExportBundleRequiredColumnRule(message="scheduled export bundle needs a value")],
    )


class ScheduledExportBundleStore(Protocol):
    """Keeps scheduled export bundles by code."""

    def find(self, code: str) -> ScheduledExportBundle | None: ...

    def save(self, item: ScheduledExportBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledExportBundle]: ...


@dataclass
class MemoryScheduledExportBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledExportBundle]
    order: list[str]

    def find(self, code: str) -> ScheduledExportBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledExportBundle) -> None:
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

    def list(self) -> list[ScheduledExportBundle]:
        out: list[ScheduledExportBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_export_bundle_store() -> ScheduledExportBundleStore:
    return MemoryScheduledExportBundleStore(items={}, order=[])


@dataclass
class CachedScheduledExportBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledExportBundleStore
    entries: dict[str, ScheduledExportBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledExportBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledExportBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledExportBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledExportBundle]:
        return self.inner.list()


def new_cached_scheduled_export_bundle_store(
    inner: MemoryScheduledExportBundleStore,
    ttl: int,
    clock: Clock,
) -> ScheduledExportBundleStore:
    return CachedScheduledExportBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledExportBundleQuery:
    """Selects scheduled export bundles. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledExportBundle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledExportBundle]) -> list[ScheduledExportBundle]:
        matched: list[ScheduledExportBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_export_bundles(
    store: ScheduledExportBundleStore,
    query: ScheduledExportBundleQuery,
) -> list[ScheduledExportBundle]:
    return query.apply(store.list())


class ScheduledExportBundleAdjuster(Protocol):
    """One step of the scheduled export bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledExportBundle, value: float) -> float: ...


@dataclass
class RoundingScheduledExportBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledExportBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapScheduledExportBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledExportBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumScheduledExportBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledExportBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledExportBundleEngine:
    """Runs the scheduled export bundle steps in order and keeps a trace of each."""

    steps: list[ScheduledExportBundleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledExportBundle) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[ScheduledExportBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_export_bundle_engine() -> ScheduledExportBundleEngine:
    return ScheduledExportBundleEngine(
        steps=[RoundingScheduledExportBundleAdjuster(step=0.5), CapScheduledExportBundleAdjuster(cap=712.0), MinimumScheduledExportBundleAdjuster(minimum=20.0)],
        trace=[],
        floor=2.4,
        ceiling=52522.6,
    )


@dataclass
class ScheduledExportBundleView:
    """How screens and exports show a scheduled export bundle."""

    code: str
    label: str
    ratio: str
    column: str
    starts_at_text: str
    weight: str
    status_label: str


def to_scheduled_export_bundle_view(item: ScheduledExportBundle) -> ScheduledExportBundleView:
    return ScheduledExportBundleView(
        code=item.code,
        label=item.label,
        ratio=format(item.ratio, ".2f"),
        column=truncate(item.column, 40),
        starts_at_text=str(item.starts_at),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_export_bundle_views(items: list[ScheduledExportBundle]) -> list[ScheduledExportBundleView]:
    views: list[ScheduledExportBundleView] = []
    for item in items:
        views.append(to_scheduled_export_bundle_view(item))
    return views


def sum_scheduled_export_bundle_view(view: ScheduledExportBundleView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_starts_at = int(view.starts_at_text)
    parsed_weight = float(view.weight)
    return parsed_ratio + float(parsed_starts_at) + parsed_weight


@dataclass
class ScheduledExportBundleReport:
    """Totals of scheduled export bundles by label."""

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


def build_scheduled_export_bundle_report(
    title: str,
    items: list[ScheduledExportBundle],
    clock: Clock,
) -> ScheduledExportBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledExportBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_export_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_export_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def scheduled_export_bundle_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
