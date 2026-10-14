"""Dimension audits: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DimensionAuditStatus(StrEnum):
    """Where a dimension audit is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DimensionAudit:
    """The record of a dimension audit and its current status."""

    code: str
    name: str
    retries: int
    timezone: str
    ends_at: int
    checksum: str
    capacity: int
    source: str
    status: DimensionAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionAuditStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DimensionAuditStatus) -> bool:
        match self.status:
            case DimensionAuditStatus.REQUESTED:
                match next_:
                    case DimensionAuditStatus.GRANTED:
                        return True
                return False
            case DimensionAuditStatus.GRANTED:
                match next_:
                    case DimensionAuditStatus.REVOKED | DimensionAuditStatus.EXPIRED:
                        return True
                return False
            case DimensionAuditStatus.REVOKED:
                return next_ == DimensionAuditStatus.EXPIRED
        return False

    def move_to(self, next_: DimensionAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_total(self) -> float:
        return round(float(self.ends_at) * float(self.capacity), 2)

    def copy(self) -> DimensionAudit:
        return DimensionAudit(
            code=self.code,
            name=self.name,
            retries=self.retries,
            timezone=self.timezone,
            ends_at=self.ends_at,
            checksum=self.checksum,
            capacity=self.capacity,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_dimension_audit(code: str, name: str) -> DimensionAudit:
    """Starts a dimension audit in status requested."""
    return DimensionAudit(
        code=code,
        name=name,
        retries=0,
        timezone="",
        ends_at=0,
        checksum="",
        capacity=0,
        source="",
        status=DimensionAuditStatus.REQUESTED,
    )


class DimensionAuditRule(Protocol):
    """A rule a dimension audit must pass. Check returns its problems, or none."""

    def check(self, item: DimensionAudit) -> list[str]: ...


@dataclass
class DimensionAuditCodePrefixRule:
    prefix: str

    def check(self, item: DimensionAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DimensionAuditRequiredChecksumRule:
    message: str

    def check(self, item: DimensionAudit) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionAuditRetriesRangeRule:
    min: int
    max: int

    def check(self, item: DimensionAudit) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DimensionAuditTimezoneLengthRule:
    max_length: int

    def check(self, item: DimensionAudit) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionAuditNameLengthRule:
    max_length: int

    def check(self, item: DimensionAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionAuditChecksumLengthRule:
    max_length: int

    def check(self, item: DimensionAudit) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionAuditValidator:
    """Runs every rule of a dimension audit."""

    rules: list[DimensionAuditRule]

    def validate(self, item: DimensionAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DimensionAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_audit_validator() -> DimensionAuditValidator:
    return DimensionAuditValidator(
        rules=[DimensionAuditCodePrefixRule(prefix="X"), DimensionAuditRequiredChecksumRule(message="dimension audit needs this field"), DimensionAuditRetriesRangeRule(min=32, max=64), DimensionAuditTimezoneLengthRule(max_length=1000), DimensionAuditNameLengthRule(max_length=16), DimensionAuditChecksumLengthRule(max_length=1000)],
    )


class DimensionAuditStore(Protocol):
    """Keeps dimension audits by code."""

    def find(self, code: str) -> DimensionAudit | None: ...

    def save(self, item: DimensionAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionAudit]: ...


@dataclass
class MemoryDimensionAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionAudit]
    order: list[str]

    def find(self, code: str) -> DimensionAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionAudit) -> None:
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

    def list(self) -> list[DimensionAudit]:
        out: list[DimensionAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_audit_store() -> DimensionAuditStore:
    return MemoryDimensionAuditStore(items={}, order=[])


@dataclass
class CachedDimensionAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionAuditStore
    entries: dict[str, DimensionAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionAudit]:
        return self.inner.list()


def new_cached_dimension_audit_store(
    inner: MemoryDimensionAuditStore,
    ttl: int,
    clock: Clock,
) -> DimensionAuditStore:
    return CachedDimensionAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionAuditQuery:
    """Selects dimension audits. Empty fields match all."""

    source: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionAudit) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionAudit]) -> list[DimensionAudit]:
        matched: list[DimensionAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_audits(store: DimensionAuditStore, query: DimensionAuditQuery) -> list[DimensionAudit]:
    return query.apply(store.list())


class DimensionAuditModifier(Protocol):
    """One step of the dimension audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionAudit, value: float) -> float: ...


@dataclass
class PercentDimensionAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DimensionAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceDimensionAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: DimensionAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredDimensionAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DimensionAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedDimensionAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DimensionAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDimensionAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DimensionAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DimensionAuditEngine:
    """Runs the dimension audit steps in order and keeps a trace of each."""

    steps: list[DimensionAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DimensionAudit) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DimensionAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_dimension_audit_engine(flags: Registry) -> DimensionAuditEngine:
    return DimensionAuditEngine(
        steps=[PercentDimensionAuditAdjuster(percent=1.9), SourceDimensionAuditAdjuster(factors={"east": 1.34}), TieredDimensionAuditAdjuster(bounds=[418.0, 2120.0, 5013.0, 9915.0], rates=[0.92, 0.83, 1.12, 0.89]), FlaggedDimensionAuditAdjuster(flags=flags, flag="dimension-audit-manual", percent=8.8), CapDimensionAuditAdjuster(cap=49280.0)],
        trace=[],
        floor=4.8,
        ceiling=43309.6,
    )


@dataclass
class DimensionAuditView:
    """How screens and exports show a dimension audit."""

    code_text: str
    name_text: str
    retries_text: str
    timezone: str
    ends_at: str
    checksum_text: str
    capacity: str
    source: str
    status_label: str


def to_dimension_audit_view(item: DimensionAudit) -> DimensionAuditView:
    return DimensionAuditView(
        code_text=item.code,
        name_text=item.name,
        retries_text=str(item.retries),
        timezone=item.timezone,
        ends_at=str(item.ends_at),
        checksum_text=item.checksum,
        capacity=str(item.capacity),
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_dimension_audit_views(items: list[DimensionAudit]) -> list[DimensionAuditView]:
    views: list[DimensionAuditView] = []
    for item in items:
        views.append(to_dimension_audit_view(item))
    return views


def sum_dimension_audit_view(view: DimensionAuditView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_ends_at = int(view.ends_at)
    parsed_capacity = int(view.capacity)
    return float(parsed_retries) + float(parsed_ends_at) + float(parsed_capacity)


@dataclass
class DimensionAuditReport:
    """Totals of dimension audits by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_dimension_audit_report(title: str, items: list[DimensionAudit], clock: Clock) -> DimensionAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return DimensionAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def dimension_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def normalize_dimension_audit_code(code: str) -> str:
    """Puts a dimension audit code in its canonical DA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DA-"):
        return clean
    return f"DA-{clean.replace(' ', '-')}"


def merge_dimension_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def dimension_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
