"""Certification checkpoints: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.quota.certification_rollup import CertificationRollup
from acme_data.domains.catalogops.certification.quota.regional_certification_claim import (
    normalize_regional_certification_claim_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CertificationCheckpointStatus(StrEnum):
    """Where a certification checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CertificationCheckpoint:
    """The record of a certification checkpoint and its current status."""

    code: str
    name: str
    window_days: int
    column: str
    attributes: dict[str, str]
    reviewer: str
    status: CertificationCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CertificationCheckpointStatus) -> bool:
        match self.status:
            case CertificationCheckpointStatus.DRAFT:
                match next_:
                    case CertificationCheckpointStatus.ACTIVE | CertificationCheckpointStatus.SUSPENDED:
                        return True
                return False
            case CertificationCheckpointStatus.PENDING:
                match next_:
                    case CertificationCheckpointStatus.CLOSED:
                        return True
                return False
            case CertificationCheckpointStatus.ACTIVE:
                match next_:
                    case CertificationCheckpointStatus.CLOSED:
                        return True
                return False
            case CertificationCheckpointStatus.SUSPENDED:
                match next_:
                    case CertificationCheckpointStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'certification checkpoint'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> CertificationCheckpoint:
        return CertificationCheckpoint(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            column=self.column,
            attributes=self.attributes,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_certification_checkpoint(code: str, name: str) -> CertificationCheckpoint:
    """Starts a certification checkpoint in status draft."""
    return CertificationCheckpoint(
        code=code,
        name=name,
        window_days=0,
        column="",
        attributes={},
        reviewer="",
        status=CertificationCheckpointStatus.DRAFT,
    )


class CertificationCheckpointRule(Protocol):
    """A rule a certification checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: CertificationCheckpoint) -> list[str]: ...


@dataclass
class CertificationCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: CertificationCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CertificationCheckpointWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: CertificationCheckpoint) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class CertificationCheckpointRequiredNameRule:
    message: str

    def check(self, item: CertificationCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationCheckpointColumnLengthRule:
    max_length: int

    def check(self, item: CertificationCheckpoint) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationCheckpointNameLengthRule:
    max_length: int

    def check(self, item: CertificationCheckpoint) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: CertificationCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationCheckpointValidator:
    """Runs every rule of a certification checkpoint."""

    rules: list[CertificationCheckpointRule]

    def validate(self, item: CertificationCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CertificationCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_checkpoint_validator() -> CertificationCheckpointValidator:
    return CertificationCheckpointValidator(
        rules=[CertificationCheckpointCodePrefixRule(prefix="ACM"), CertificationCheckpointWindowDaysRangeRule(min=120, max=1000), CertificationCheckpointRequiredNameRule(message="certification checkpoint needs an entry"), CertificationCheckpointColumnLengthRule(max_length=120), CertificationCheckpointNameLengthRule(max_length=1000), CertificationCheckpointCodeLengthRule(max_length=3600)],
    )


class CertificationCheckpointStore(Protocol):
    """Keeps certification checkpoints by code."""

    def find(self, code: str) -> CertificationCheckpoint | None: ...

    def save(self, item: CertificationCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationCheckpoint]: ...


@dataclass
class MemoryCertificationCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationCheckpoint]
    order: list[str]

    def find(self, code: str) -> CertificationCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationCheckpoint) -> None:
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

    def list(self) -> list[CertificationCheckpoint]:
        out: list[CertificationCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_checkpoint_store() -> CertificationCheckpointStore:
    return MemoryCertificationCheckpointStore(items={}, order=[])


@dataclass
class CachedCertificationCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationCheckpointStore
    entries: dict[str, CertificationCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationCheckpoint]:
        return self.inner.list()


def new_cached_certification_checkpoint_store(
    inner: MemoryCertificationCheckpointStore,
    ttl: int,
    clock: Clock,
) -> CertificationCheckpointStore:
    return CachedCertificationCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationCheckpointQuery:
    """Selects certification checkpoints. Empty fields match all."""

    name: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationCheckpoint) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationCheckpoint]) -> list[CertificationCheckpoint]:
        matched: list[CertificationCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_checkpoints(
    store: CertificationCheckpointStore,
    query: CertificationCheckpointQuery,
) -> list[CertificationCheckpoint]:
    return query.apply(store.list())


class CertificationCheckpointModifier(Protocol):
    """One step of the certification checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationCheckpoint, value: float) -> float: ...


@dataclass
class PercentCertificationCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CertificationCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCertificationCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CertificationCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapCertificationCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CertificationCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameCertificationCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CertificationCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CertificationCheckpointEngine:
    """Runs the certification checkpoint steps in order and keeps a trace of each."""

    steps: list[CertificationCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CertificationCheckpoint) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CertificationCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_certification_checkpoint_engine() -> CertificationCheckpointEngine:
    return CertificationCheckpointEngine(
        steps=[PercentCertificationCheckpointAdjuster(percent=24.8), MinimumCertificationCheckpointAdjuster(minimum=1.8), CapCertificationCheckpointAdjuster(cap=33523.0), NameCertificationCheckpointAdjuster(factors={"online": 1.28, "west": 1.11})],
        trace=[],
        floor=4.8,
        ceiling=43164.3,
    )


@dataclass
class CertificationCheckpointView:
    """How screens and exports show a certification checkpoint."""

    code_text: str
    name: str
    window_days: str
    column: str
    reviewer_text: str
    status_label: str


def to_certification_checkpoint_view(item: CertificationCheckpoint) -> CertificationCheckpointView:
    return CertificationCheckpointView(
        code_text=item.code,
        name=truncate(item.name, 80),
        window_days=str(item.window_days),
        column=truncate(item.column, 64),
        reviewer_text=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_certification_checkpoint_views(items: list[CertificationCheckpoint]) -> list[CertificationCheckpointView]:
    views: list[CertificationCheckpointView] = []
    for item in items:
        views.append(to_certification_checkpoint_view(item))
    return views


def sum_certification_checkpoint_view(view: CertificationCheckpointView) -> float:
    parsed_window_days = int(view.window_days)
    return float(parsed_window_days)


@dataclass
class CertificationCheckpointReport:
    """Totals of certification checkpoints by name."""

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


def build_certification_checkpoint_report(
    title: str,
    items: list[CertificationCheckpoint],
    clock: Clock,
) -> CertificationCheckpointReport:
    groups: dict[str, list[CertificationCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CertificationCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return CertificationCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def certification_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def merge_certification_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def certification_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40993.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40993.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_certification_checkpoint(score: float) -> str:
    """Names the band a certification checkpoint score falls in."""
    if score < 2.4:
        return "medium"
    if score < 52.7:
        return "minimal"
    if score < 83.5:
        return "ok"
    return "elevated"


def summarize_certification_rollups_for_checkpoint(items: list[CertificationRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_certification_checkpoints_from_rollup(items: list[CertificationRollup]) -> list[CertificationCheckpoint]:
    out: list[CertificationCheckpoint] = []
    for item in items:
        derived = new_certification_checkpoint(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_certification_checkpoint(item: CertificationCheckpoint) -> str:
    return normalize_regional_certification_claim_code(item.code)
