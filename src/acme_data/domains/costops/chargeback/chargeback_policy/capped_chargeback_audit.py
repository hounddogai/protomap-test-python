"""Capped chargeback audits: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class CappedChargebackAuditStatus(StrEnum):
    """Where a capped chargeback audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedChargebackAudit:
    """A capped chargeback audit as the chargeback team keeps it."""

    code: str
    title: str
    source: str
    ends_at: int
    archived: bool
    accuracy: float
    locale: str
    capacity: int
    partition: str
    status: CappedChargebackAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedChargebackAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedChargebackAuditStatus) -> bool:
        match self.status:
            case CappedChargebackAuditStatus.DRAFT:
                return next_ == CappedChargebackAuditStatus.PENDING or next_ == CappedChargebackAuditStatus.CLOSED
            case CappedChargebackAuditStatus.PENDING:
                return next_ == CappedChargebackAuditStatus.SUSPENDED or next_ == CappedChargebackAuditStatus.CLOSED
            case CappedChargebackAuditStatus.ACTIVE:
                return next_ == CappedChargebackAuditStatus.SUSPENDED or next_ == CappedChargebackAuditStatus.CLOSED
            case CappedChargebackAuditStatus.SUSPENDED:
                return next_ == CappedChargebackAuditStatus.CLOSED
        return False

    def move_to(self, next_: CappedChargebackAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped chargeback audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_total(self) -> float:
        return round(float(self.capacity) + float(self.ends_at), 2)

    def copy(self) -> CappedChargebackAudit:
        return CappedChargebackAudit(
            code=self.code,
            title=self.title,
            source=self.source,
            ends_at=self.ends_at,
            archived=self.archived,
            accuracy=self.accuracy,
            locale=self.locale,
            capacity=self.capacity,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_capped_chargeback_audit(code: str, title: str) -> CappedChargebackAudit:
    """Starts a capped chargeback audit in status draft."""
    return CappedChargebackAudit(
        code=code,
        title=title,
        source="",
        ends_at=0,
        archived=False,
        accuracy=0.0,
        locale="",
        capacity=0,
        partition="",
        status=CappedChargebackAuditStatus.DRAFT,
    )


class CappedChargebackAuditRule(Protocol):
    """A rule a capped chargeback audit must pass. Check returns its problems, or none."""

    def check(self, item: CappedChargebackAudit) -> list[str]: ...


@dataclass
class CappedChargebackAuditRequiredLocaleRule:
    message: str

    def check(self, item: CappedChargebackAudit) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedChargebackAuditEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedChargebackAudit) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedChargebackAuditLocaleLengthRule:
    max_length: int

    def check(self, item: CappedChargebackAudit) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedChargebackAuditAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedChargebackAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class CappedChargebackAuditTitleLengthRule:
    max_length: int

    def check(self, item: CappedChargebackAudit) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedChargebackAuditValidator:
    """Runs every rule of a capped chargeback audit."""

    rules: list[CappedChargebackAuditRule]

    def validate(self, item: CappedChargebackAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedChargebackAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedChargebackAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_chargeback_audit_validator() -> CappedChargebackAuditValidator:
    return CappedChargebackAuditValidator(
        rules=[CappedChargebackAuditRequiredLocaleRule(message="capped chargeback audit needs an entry"), CappedChargebackAuditEndsAtRangeRule(min=120, max=86400), CappedChargebackAuditLocaleLengthRule(max_length=80), CappedChargebackAuditAllowedCodeRule(allowed=["rolling", "scheduled"]), CappedChargebackAuditTitleLengthRule(max_length=32)],
    )


class CappedChargebackAuditStore(Protocol):
    """Keeps capped chargeback audits by code."""

    def find(self, code: str) -> CappedChargebackAudit | None: ...

    def save(self, item: CappedChargebackAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedChargebackAudit]: ...


@dataclass
class MemoryCappedChargebackAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedChargebackAudit]
    order: list[str]

    def find(self, code: str) -> CappedChargebackAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedChargebackAudit) -> None:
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

    def list(self) -> list[CappedChargebackAudit]:
        out: list[CappedChargebackAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_chargeback_audit_store() -> CappedChargebackAuditStore:
    return MemoryCappedChargebackAuditStore(items={}, order=[])


@dataclass
class CachedCappedChargebackAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedChargebackAuditStore
    entries: dict[str, CappedChargebackAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedChargebackAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedChargebackAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedChargebackAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedChargebackAudit]:
        return self.inner.list()


def new_cached_capped_chargeback_audit_store(
    inner: MemoryCappedChargebackAuditStore,
    ttl: int,
    clock: Clock,
) -> CappedChargebackAuditStore:
    return CachedCappedChargebackAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedChargebackAuditQuery:
    """Selects capped chargeback audits. Empty fields match all."""

    source: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedChargebackAudit) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedChargebackAudit]) -> list[CappedChargebackAudit]:
        matched: list[CappedChargebackAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_chargeback_audits(
    store: CappedChargebackAuditStore,
    query: CappedChargebackAuditQuery,
) -> list[CappedChargebackAudit]:
    return query.apply(store.list())


class CappedChargebackAuditStep(Protocol):
    """One step of the capped chargeback audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedChargebackAudit, value: float) -> float: ...


@dataclass
class CappedChargebackAuditAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: CappedChargebackAudit, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class PercentCappedChargebackAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedChargebackAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceCappedChargebackAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: CappedChargebackAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapCappedChargebackAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedChargebackAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedCappedChargebackAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedChargebackAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedChargebackAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedChargebackAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedChargebackAuditEngine:
    """Runs the capped chargeback audit steps in order and keeps a trace of each."""

    steps: list[CappedChargebackAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedChargebackAudit) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[CappedChargebackAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_chargeback_audit_engine(flags: Registry) -> CappedChargebackAuditEngine:
    return CappedChargebackAuditEngine(
        steps=[CappedChargebackAuditAccuracyOffsetAdjuster(weight=0.93), PercentCappedChargebackAuditAdjuster(percent=-4.2), SourceCappedChargebackAuditAdjuster(factors={"west": 1.34}), CapCappedChargebackAuditAdjuster(cap=48479.0), FlaggedCappedChargebackAuditAdjuster(flags=flags, flag="capped-chargeback-audit-lenient", percent=-1.9), MinimumCappedChargebackAuditAdjuster(minimum=30.6)],
        trace=[],
        floor=4.4,
        ceiling=71950.3,
    )


@dataclass
class CappedChargebackAuditView:
    """How screens and exports show a capped chargeback audit."""

    code: str
    title: str
    source_text: str
    ends_at: str
    archived_text: str
    accuracy: str
    locale: str
    capacity: str
    partition: str
    status_label: str


def to_capped_chargeback_audit_view(item: CappedChargebackAudit) -> CappedChargebackAuditView:
    return CappedChargebackAuditView(
        code=item.code,
        title=item.title,
        source_text=item.source,
        ends_at=str(item.ends_at),
        archived_text=f"{item.archived}",
        accuracy=format(item.accuracy, ".2f"),
        locale=item.locale,
        capacity=str(item.capacity),
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_capped_chargeback_audit_views(items: list[CappedChargebackAudit]) -> list[CappedChargebackAuditView]:
    views: list[CappedChargebackAuditView] = []
    for item in items:
        views.append(to_capped_chargeback_audit_view(item))
    return views


def sum_capped_chargeback_audit_view(view: CappedChargebackAuditView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_accuracy = float(view.accuracy)
    parsed_capacity = int(view.capacity)
    return float(parsed_ends_at) + parsed_accuracy + float(parsed_capacity)


def normalize_capped_chargeback_audit_code(code: str) -> str:
    """Puts a capped chargeback audit code in its canonical CCA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CCA-"):
        return clean
    return f"CCA-{clean.replace(' ', '-')}"


def classify_capped_chargeback_audit(score: float) -> str:
    """Names the band a capped chargeback audit score falls in."""
    if score < 12.8:
        return "medium"
    if score < 33.7:
        return "critical"
    return "ok"


def merge_capped_chargeback_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_chargeback_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93459.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93459.0:
            break
        spent += amount
        accepted += 1
    return accepted
