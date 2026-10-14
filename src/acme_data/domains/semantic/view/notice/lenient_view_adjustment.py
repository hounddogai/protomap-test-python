"""Lenient view adjustments: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientViewAdjustmentStatus(StrEnum):
    """Where a lenient view adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientViewAdjustment:
    """One lenient view adjustment, with what the planners need to act on it."""

    code: str
    title: str
    feature_name: str
    capacity: int
    batch_size: int
    country: str
    amount: float
    ratio: float
    status: LenientViewAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientViewAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientViewAdjustmentStatus) -> bool:
        match self.status:
            case LenientViewAdjustmentStatus.IDLE:
                return next_ == LenientViewAdjustmentStatus.DRAINING
            case LenientViewAdjustmentStatus.WARMING:
                match next_:
                    case LenientViewAdjustmentStatus.DRAINING | LenientViewAdjustmentStatus.STOPPED:
                        return True
                return False
            case LenientViewAdjustmentStatus.READY:
                match next_:
                    case LenientViewAdjustmentStatus.DRAINING | LenientViewAdjustmentStatus.STOPPED:
                        return True
                return False
            case LenientViewAdjustmentStatus.DRAINING:
                return next_ == LenientViewAdjustmentStatus.STOPPED
        return False

    def move_to(self, next_: LenientViewAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient view adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_load(self) -> float:
        return round(float(self.capacity) - float(self.batch_size), 2)

    def copy(self) -> LenientViewAdjustment:
        return LenientViewAdjustment(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            capacity=self.capacity,
            batch_size=self.batch_size,
            country=self.country,
            amount=self.amount,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_lenient_view_adjustment(code: str, title: str) -> LenientViewAdjustment:
    """Starts a lenient view adjustment in status idle."""
    return LenientViewAdjustment(
        code=code,
        title=title,
        feature_name="",
        capacity=0,
        batch_size=0,
        country="",
        amount=0.0,
        ratio=0.0,
        status=LenientViewAdjustmentStatus.IDLE,
    )


class LenientViewAdjustmentRule(Protocol):
    """A rule a lenient view adjustment must pass. Check returns its problems, or none."""

    def check(self, item: LenientViewAdjustment) -> list[str]: ...


@dataclass
class LenientViewAdjustmentCapacityRangeRule:
    min: int
    max: int

    def check(self, item: LenientViewAdjustment) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class LenientViewAdjustmentFeatureNameLengthRule:
    max_length: int

    def check(self, item: LenientViewAdjustment) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientViewAdjustmentBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: LenientViewAdjustment) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientViewAdjustmentRatioRangeRule:
    min: float
    max: float

    def check(self, item: LenientViewAdjustment) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientViewAdjustmentValidator:
    """Runs every rule of a lenient view adjustment."""

    rules: list[LenientViewAdjustmentRule]

    def validate(self, item: LenientViewAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientViewAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientViewAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_view_adjustment_validator() -> LenientViewAdjustmentValidator:
    return LenientViewAdjustmentValidator(
        rules=[LenientViewAdjustmentCapacityRangeRule(min=1000, max=3600), LenientViewAdjustmentFeatureNameLengthRule(max_length=1000), LenientViewAdjustmentBatchSizeRangeRule(min=16, max=86400), LenientViewAdjustmentRatioRangeRule(min=2.7, max=2473.9)],
    )


class LenientViewAdjustmentStore(Protocol):
    """Keeps lenient view adjustments by code."""

    def find(self, code: str) -> LenientViewAdjustment | None: ...

    def save(self, item: LenientViewAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientViewAdjustment]: ...


@dataclass
class MemoryLenientViewAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientViewAdjustment]
    order: list[str]

    def find(self, code: str) -> LenientViewAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientViewAdjustment) -> None:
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

    def list(self) -> list[LenientViewAdjustment]:
        out: list[LenientViewAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_view_adjustment_store() -> LenientViewAdjustmentStore:
    return MemoryLenientViewAdjustmentStore(items={}, order=[])


@dataclass
class CachedLenientViewAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientViewAdjustmentStore
    entries: dict[str, LenientViewAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientViewAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientViewAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientViewAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientViewAdjustment]:
        return self.inner.list()


def new_cached_lenient_view_adjustment_store(
    inner: MemoryLenientViewAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> LenientViewAdjustmentStore:
    return CachedLenientViewAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientViewAdjustmentQuery:
    """Selects lenient view adjustments. Empty fields match all."""

    country: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientViewAdjustment) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientViewAdjustment]) -> list[LenientViewAdjustment]:
        matched: list[LenientViewAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_view_adjustments(
    store: LenientViewAdjustmentStore,
    query: LenientViewAdjustmentQuery,
) -> list[LenientViewAdjustment]:
    return query.apply(store.list())


@dataclass
class LenientViewAdjustmentView:
    """How screens and exports show a lenient view adjustment."""

    code: str
    title_text: str
    feature_name_text: str
    capacity: str
    batch_size: str
    country: str
    amount_text: str
    ratio_text: str
    status_label: str


def to_lenient_view_adjustment_view(item: LenientViewAdjustment) -> LenientViewAdjustmentView:
    return LenientViewAdjustmentView(
        code=truncate(item.code, 80),
        title_text=item.title,
        feature_name_text=item.feature_name,
        capacity=str(item.capacity),
        batch_size=str(item.batch_size),
        country=item.country,
        amount_text=format(item.amount, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_view_adjustment_views(items: list[LenientViewAdjustment]) -> list[LenientViewAdjustmentView]:
    views: list[LenientViewAdjustmentView] = []
    for item in items:
        views.append(to_lenient_view_adjustment_view(item))
    return views


def sum_lenient_view_adjustment_view(view: LenientViewAdjustmentView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_batch_size = int(view.batch_size)
    parsed_amount = float(view.amount_text)
    return float(parsed_capacity) + float(parsed_batch_size) + parsed_amount


@dataclass
class LenientViewAdjustmentReport:
    """Totals of lenient view adjustments by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_lenient_view_adjustment_report(
    title: str,
    items: list[LenientViewAdjustment],
    clock: Clock,
) -> LenientViewAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientViewAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientViewAdjustmentWorkflow:
    """Moves lenient view adjustments through their life cycle and keeps a journal of what it did."""

    store: LenientViewAdjustmentStore
    validator: LenientViewAdjustmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient view adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientViewAdjustmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient view adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientViewAdjustmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_lenient_view_adjustment_workflow(
    store: LenientViewAdjustmentStore,
    clock: Clock,
) -> LenientViewAdjustmentWorkflow:
    return LenientViewAdjustmentWorkflow(
        store=store,
        validator=default_lenient_view_adjustment_validator(),
        clock=clock,
        journal=[],
    )


def probe_lenient_view_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-view-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_lenient_view_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
