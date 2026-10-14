"""Measure audits: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MeasureAuditStatus(StrEnum):
    """Where a measure audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MeasureAudit:
    """A measure audit. Its code is unique within a tenant."""

    code: str
    title: str
    attributes: dict[str, str]
    freshness_hours: int
    starts_at: int
    tags: list[str]
    status: MeasureAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MeasureAuditStatus) -> bool:
        match self.status:
            case MeasureAuditStatus.DRAFT:
                match next_:
                    case MeasureAuditStatus.PENDING | MeasureAuditStatus.CLOSED:
                        return True
                return False
            case MeasureAuditStatus.PENDING:
                match next_:
                    case MeasureAuditStatus.ACTIVE:
                        return True
                return False
            case MeasureAuditStatus.ACTIVE:
                match next_:
                    case MeasureAuditStatus.SUSPENDED | MeasureAuditStatus.CLOSED:
                        return True
                return False
            case MeasureAuditStatus.SUSPENDED:
                match next_:
                    case MeasureAuditStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: MeasureAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_value(self) -> float:
        return round(float(self.starts_at) * float(self.freshness_hours), 2)

    def copy(self) -> MeasureAudit:
        return MeasureAudit(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            freshness_hours=self.freshness_hours,
            starts_at=self.starts_at,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_measure_audit(code: str, title: str) -> MeasureAudit:
    """Starts a measure audit in status draft."""
    return MeasureAudit(
        code=code,
        title=title,
        attributes={},
        freshness_hours=0,
        starts_at=0,
        tags=[],
        status=MeasureAuditStatus.DRAFT,
    )


class MeasureAuditRule(Protocol):
    """A rule a measure audit must pass. Check returns its problems, or none."""

    def check(self, item: MeasureAudit) -> list[str]: ...


@dataclass
class MeasureAuditAllowedCodeRule:
    allowed: list[str]

    def check(self, item: MeasureAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class MeasureAuditCodeLengthRule:
    max_length: int

    def check(self, item: MeasureAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureAuditCodePrefixRule:
    prefix: str

    def check(self, item: MeasureAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MeasureAuditValidator:
    """Runs every rule of a measure audit."""

    rules: list[MeasureAuditRule]

    def validate(self, item: MeasureAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MeasureAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_audit_validator() -> MeasureAuditValidator:
    return MeasureAuditValidator(
        rules=[MeasureAuditAllowedCodeRule(allowed=["rolling", "rolling", "manual"]), MeasureAuditCodeLengthRule(max_length=255), MeasureAuditCodePrefixRule(prefix="REF")],
    )


class MeasureAuditStore(Protocol):
    """Keeps measure audits by code."""

    def find(self, code: str) -> MeasureAudit | None: ...

    def save(self, item: MeasureAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureAudit]: ...


@dataclass
class MemoryMeasureAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureAudit]
    order: list[str]

    def find(self, code: str) -> MeasureAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureAudit) -> None:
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

    def list(self) -> list[MeasureAudit]:
        out: list[MeasureAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_audit_store() -> MeasureAuditStore:
    return MemoryMeasureAuditStore(items={}, order=[])


@dataclass
class CachedMeasureAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureAuditStore
    entries: dict[str, MeasureAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureAudit]:
        return self.inner.list()


def new_cached_measure_audit_store(inner: MemoryMeasureAuditStore, ttl: int, clock: Clock) -> MeasureAuditStore:
    return CachedMeasureAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureAuditQuery:
    """Selects measure audits. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureAudit) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureAudit]) -> list[MeasureAudit]:
        matched: list[MeasureAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_audits(store: MeasureAuditStore, query: MeasureAuditQuery) -> list[MeasureAudit]:
    return query.apply(store.list())


class MeasureAuditModifier(Protocol):
    """One step of the measure audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureAudit, value: float) -> float: ...


@dataclass
class MinimumMeasureAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MeasureAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentMeasureAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MeasureAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleMeasureAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: MeasureAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedMeasureAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MeasureAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapMeasureAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MeasureAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MeasureAuditEngine:
    """Runs the measure audit steps in order and keeps a trace of each."""

    steps: list[MeasureAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MeasureAudit) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[MeasureAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_measure_audit_engine(flags: Registry) -> MeasureAuditEngine:
    return MeasureAuditEngine(
        steps=[MinimumMeasureAuditAdjuster(minimum=0.6), PercentMeasureAuditAdjuster(percent=7.8), TitleMeasureAuditAdjuster(factors={"retail": 1.23}), FlaggedMeasureAuditAdjuster(flags=flags, flag="measure-audit-pending", percent=4.3), CapMeasureAuditAdjuster(cap=20130.0)],
        trace=[],
        floor=0.2,
        ceiling=87572.5,
    )


@dataclass
class MeasureAuditView:
    """How screens and exports show a measure audit."""

    code: str
    title_text: str
    freshness_hours: str
    starts_at: str
    status_label: str


def to_measure_audit_view(item: MeasureAudit) -> MeasureAuditView:
    return MeasureAuditView(
        code=item.code,
        title_text=item.title,
        freshness_hours=str(item.freshness_hours),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_measure_audit_views(items: list[MeasureAudit]) -> list[MeasureAuditView]:
    views: list[MeasureAuditView] = []
    for item in items:
        views.append(to_measure_audit_view(item))
    return views


def sum_measure_audit_view(view: MeasureAuditView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_freshness_hours) + float(parsed_starts_at)


@dataclass
class MeasureAuditReport:
    """Totals of measure audits by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_measure_audit_report(title: str, items: list[MeasureAudit], clock: Clock) -> MeasureAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return MeasureAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def measure_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61344.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61344.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_measure_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("measure-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
