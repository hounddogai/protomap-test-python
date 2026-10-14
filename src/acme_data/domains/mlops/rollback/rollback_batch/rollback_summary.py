"""Rollback summaries: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.override_item.legacy_feature_view_baseline import (
    LegacyFeatureViewBaseline,
    classify_legacy_feature_view_baseline,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollbackSummaryStatus(StrEnum):
    """Where a rollback summary is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollbackSummary:
    """One rollback summary, with what the planners need to act on it."""

    code: str
    name: str
    drift: float
    timezone: str
    active: bool
    bytes_scanned: int
    created_at: int
    title: str
    threshold: float
    revision: int
    maximum: float
    status: RollbackSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackSummaryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollbackSummaryStatus) -> bool:
        match self.status:
            case RollbackSummaryStatus.DRAFT:
                match next_:
                    case RollbackSummaryStatus.SUSPENDED | RollbackSummaryStatus.CLOSED:
                        return True
                return False
            case RollbackSummaryStatus.PENDING:
                return next_ == RollbackSummaryStatus.ACTIVE or next_ == RollbackSummaryStatus.CLOSED
            case RollbackSummaryStatus.ACTIVE:
                match next_:
                    case RollbackSummaryStatus.SUSPENDED | RollbackSummaryStatus.CLOSED:
                        return True
                return False
            case RollbackSummaryStatus.SUSPENDED:
                return next_ == RollbackSummaryStatus.CLOSED
        return False

    def move_to(self, next_: RollbackSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'rollback summary'} {self.code}"

    def projected_total(self) -> float:
        return round(self.threshold - float(self.revision), 2)

    def copy(self) -> RollbackSummary:
        return RollbackSummary(
            code=self.code,
            name=self.name,
            drift=self.drift,
            timezone=self.timezone,
            active=self.active,
            bytes_scanned=self.bytes_scanned,
            created_at=self.created_at,
            title=self.title,
            threshold=self.threshold,
            revision=self.revision,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rollback_summary(code: str, name: str) -> RollbackSummary:
    """Starts a rollback summary in status draft."""
    return RollbackSummary(
        code=code,
        name=name,
        drift=0.0,
        timezone="",
        active=False,
        bytes_scanned=0,
        created_at=0,
        title="",
        threshold=0.0,
        revision=0,
        maximum=0.0,
        status=RollbackSummaryStatus.DRAFT,
    )


class RollbackSummaryRule(Protocol):
    """A rule a rollback summary must pass. Check returns its problems, or none."""

    def check(self, item: RollbackSummary) -> list[str]: ...


@dataclass
class RollbackSummaryBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: RollbackSummary) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class RollbackSummaryAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: RollbackSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is not allowed"]
        return []


@dataclass
class RollbackSummaryCodeLengthRule:
    max_length: int

    def check(self, item: RollbackSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackSummaryTitleLengthRule:
    max_length: int

    def check(self, item: RollbackSummary) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackSummaryRequiredCodeRule:
    message: str

    def check(self, item: RollbackSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackSummaryCodePrefixRule:
    prefix: str

    def check(self, item: RollbackSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollbackSummaryValidator:
    """Runs every rule of a rollback summary."""

    rules: list[RollbackSummaryRule]

    def validate(self, item: RollbackSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_summary_validator() -> RollbackSummaryValidator:
    return RollbackSummaryValidator(
        rules=[RollbackSummaryBytesScannedRangeRule(min=80, max=86400), RollbackSummaryAllowedTimezoneRule(allowed=["manual"]), RollbackSummaryCodeLengthRule(max_length=120), RollbackSummaryTitleLengthRule(max_length=1000), RollbackSummaryRequiredCodeRule(message="rollback summary needs an entry"), RollbackSummaryCodePrefixRule(prefix="OPS")],
    )


class RollbackSummaryStore(Protocol):
    """Keeps rollback summaries by code."""

    def find(self, code: str) -> RollbackSummary | None: ...

    def save(self, item: RollbackSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackSummary]: ...


@dataclass
class MemoryRollbackSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackSummary]
    order: list[str]

    def find(self, code: str) -> RollbackSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackSummary) -> None:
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

    def list(self) -> list[RollbackSummary]:
        out: list[RollbackSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_summary_store() -> RollbackSummaryStore:
    return MemoryRollbackSummaryStore(items={}, order=[])


@dataclass
class CachedRollbackSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackSummaryStore
    entries: dict[str, RollbackSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackSummary]:
        return self.inner.list()


def new_cached_rollback_summary_store(
    inner: MemoryRollbackSummaryStore,
    ttl: int,
    clock: Clock,
) -> RollbackSummaryStore:
    return CachedRollbackSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackSummaryQuery:
    """Selects rollback summaries. Empty fields match all."""

    name: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackSummary]) -> list[RollbackSummary]:
        matched: list[RollbackSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_summaries(store: RollbackSummaryStore, query: RollbackSummaryQuery) -> list[RollbackSummary]:
    return query.apply(store.list())


class RollbackSummaryAdjuster(Protocol):
    """One step of the rollback summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackSummary, value: float) -> float: ...


@dataclass
class NameRollbackSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RollbackSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRollbackSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollbackSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRollbackSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollbackSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollbackSummaryRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: RollbackSummary, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class RoundingRollbackSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollbackSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRollbackSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollbackSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollbackSummaryEngine:
    """Runs the rollback summary steps in order and keeps a trace of each."""

    steps: list[RollbackSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollbackSummary) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollbackSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rollback_summary_engine() -> RollbackSummaryEngine:
    return RollbackSummaryEngine(
        steps=[NameRollbackSummaryAdjuster(factors={"online": 0.81}), TieredRollbackSummaryAdjuster(bounds=[4150.0, 6079.0, 6252.0], rates=[1.01, 1.2, 0.95]), MinimumRollbackSummaryAdjuster(minimum=11.1), RollbackSummaryRevisionOffsetAdjuster(weight=1.25), RoundingRollbackSummaryAdjuster(step=0.05), CapRollbackSummaryAdjuster(cap=9067.0)],
        trace=[],
        floor=4.9,
        ceiling=23873.6,
    )


@dataclass
class RollbackSummaryView:
    """How screens and exports show a rollback summary."""

    code_text: str
    name: str
    drift: str
    timezone_text: str
    active: str
    bytes_scanned: str
    created_at: str
    title: str
    threshold_text: str
    revision: str
    maximum: str
    status_label: str


def to_rollback_summary_view(item: RollbackSummary) -> RollbackSummaryView:
    return RollbackSummaryView(
        code_text=truncate(item.code, 120),
        name=truncate(item.name, 120),
        drift=format(item.drift, ".2f"),
        timezone_text=item.timezone,
        active=f"{item.active}",
        bytes_scanned=str(item.bytes_scanned),
        created_at=str(item.created_at),
        title=item.title,
        threshold_text=format(item.threshold, ".2f"),
        revision=str(item.revision),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rollback_summary_views(items: list[RollbackSummary]) -> list[RollbackSummaryView]:
    views: list[RollbackSummaryView] = []
    for item in items:
        views.append(to_rollback_summary_view(item))
    return views


def sum_rollback_summary_view(view: RollbackSummaryView) -> float:
    parsed_drift = float(view.drift)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_created_at = int(view.created_at)
    return parsed_drift + float(parsed_bytes_scanned) + float(parsed_created_at)


@dataclass
class RollbackSummaryReport:
    """Totals of rollback summaries by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_rollback_summary_report(title: str, items: list[RollbackSummary], clock: Clock) -> RollbackSummaryReport:
    groups: dict[str, list[RollbackSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollbackSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return RollbackSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollbackSummaryWorkflow:
    """Moves rollback summaries through their life cycle and keeps a journal of what it did."""

    store: RollbackSummaryStore
    validator: RollbackSummaryValidator
    clock: Clock
    journal: list[str]
    engine: RollbackSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollbackSummaryStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollbackSummaryStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback summary {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rollback_summary_workflow(store: RollbackSummaryStore, clock: Clock) -> RollbackSummaryWorkflow:
    return RollbackSummaryWorkflow(
        store=store,
        validator=default_rollback_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_rollback_summary_engine(),
    )


def rollback_summary_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_rollback_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rollback_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_legacy_feature_view_baselines_for_summary(items: list[LegacyFeatureViewBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rollback_summaries_from_baseline(items: list[LegacyFeatureViewBaseline]) -> list[RollbackSummary]:
    out: list[RollbackSummary] = []
    for item in items:
        derived = new_rollback_summary(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def estimate_rollback_summary(item: RollbackSummary) -> str:
    return classify_legacy_feature_view_baseline(item.projected_total())
