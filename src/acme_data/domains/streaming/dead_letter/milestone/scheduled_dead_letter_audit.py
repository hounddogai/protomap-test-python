"""Scheduled dead letter audits: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.metric.global_consumer_lag_notice import GlobalConsumerLagNotice
from acme_data.domains.streaming.consumer_lag.metric.strict_consumer_lag_entry import (
    classify_strict_consumer_lag_entry,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledDeadLetterAuditStatus(StrEnum):
    """Where a scheduled dead letter audit is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledDeadLetterAudit:
    """One scheduled dead letter audit, with what the planners need to act on it."""

    code: str
    name: str
    label: str
    grace_days: int
    pinned: bool
    category: str
    minimum: float
    status: ScheduledDeadLetterAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledDeadLetterAuditStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledDeadLetterAuditStatus) -> bool:
        match self.status:
            case ScheduledDeadLetterAuditStatus.OPEN:
                match next_:
                    case ScheduledDeadLetterAuditStatus.RESOLVED:
                        return True
                return False
            case ScheduledDeadLetterAuditStatus.IN_REVIEW:
                return next_ == ScheduledDeadLetterAuditStatus.RESOLVED or next_ == ScheduledDeadLetterAuditStatus.REOPENED
            case ScheduledDeadLetterAuditStatus.RESOLVED:
                match next_:
                    case ScheduledDeadLetterAuditStatus.ARCHIVED:
                        return True
                return False
            case ScheduledDeadLetterAuditStatus.REOPENED:
                match next_:
                    case ScheduledDeadLetterAuditStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledDeadLetterAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled dead letter audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_value(self) -> float:
        return round(float(self.grace_days) + self.minimum, 2)

    def copy(self) -> ScheduledDeadLetterAudit:
        return ScheduledDeadLetterAudit(
            code=self.code,
            name=self.name,
            label=self.label,
            grace_days=self.grace_days,
            pinned=self.pinned,
            category=self.category,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_scheduled_dead_letter_audit(code: str, name: str) -> ScheduledDeadLetterAudit:
    """Starts a scheduled dead letter audit in status open."""
    return ScheduledDeadLetterAudit(
        code=code,
        name=name,
        label="",
        grace_days=0,
        pinned=False,
        category="",
        minimum=0.0,
        status=ScheduledDeadLetterAuditStatus.OPEN,
    )


class ScheduledDeadLetterAuditRule(Protocol):
    """A rule a scheduled dead letter audit must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledDeadLetterAudit) -> list[str]: ...


@dataclass
class ScheduledDeadLetterAuditRequiredNameRule:
    message: str

    def check(self, item: ScheduledDeadLetterAudit) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledDeadLetterAuditPinnedGuardRule:
    limit: int

    def check(self, item: ScheduledDeadLetterAudit) -> list[str]:
        if item.pinned and item.grace_days > self.limit:
            return [f"grace days {item.grace_days} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ScheduledDeadLetterAuditRequiredLabelRule:
    message: str

    def check(self, item: ScheduledDeadLetterAudit) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledDeadLetterAuditValidator:
    """Runs every rule of a scheduled dead letter audit."""

    rules: list[ScheduledDeadLetterAuditRule]

    def validate(self, item: ScheduledDeadLetterAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledDeadLetterAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledDeadLetterAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_dead_letter_audit_validator() -> ScheduledDeadLetterAuditValidator:
    return ScheduledDeadLetterAuditValidator(
        rules=[ScheduledDeadLetterAuditRequiredNameRule(message="scheduled dead letter audit needs an entry"), ScheduledDeadLetterAuditPinnedGuardRule(limit=16), ScheduledDeadLetterAuditRequiredLabelRule(message="scheduled dead letter audit needs an entry")],
    )


class ScheduledDeadLetterAuditStore(Protocol):
    """Keeps scheduled dead letter audits by code."""

    def find(self, code: str) -> ScheduledDeadLetterAudit | None: ...

    def save(self, item: ScheduledDeadLetterAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledDeadLetterAudit]: ...


@dataclass
class MemoryScheduledDeadLetterAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledDeadLetterAudit]
    order: list[str]

    def find(self, code: str) -> ScheduledDeadLetterAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledDeadLetterAudit) -> None:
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

    def list(self) -> list[ScheduledDeadLetterAudit]:
        out: list[ScheduledDeadLetterAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_dead_letter_audit_store() -> ScheduledDeadLetterAuditStore:
    return MemoryScheduledDeadLetterAuditStore(items={}, order=[])


@dataclass
class CachedScheduledDeadLetterAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledDeadLetterAuditStore
    entries: dict[str, ScheduledDeadLetterAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledDeadLetterAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledDeadLetterAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledDeadLetterAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledDeadLetterAudit]:
        return self.inner.list()


def new_cached_scheduled_dead_letter_audit_store(
    inner: MemoryScheduledDeadLetterAuditStore,
    ttl: int,
    clock: Clock,
) -> ScheduledDeadLetterAuditStore:
    return CachedScheduledDeadLetterAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledDeadLetterAuditQuery:
    """Selects scheduled dead letter audits. Empty fields match all."""

    category: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledDeadLetterAudit) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledDeadLetterAudit]) -> list[ScheduledDeadLetterAudit]:
        matched: list[ScheduledDeadLetterAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_dead_letter_audits(
    store: ScheduledDeadLetterAuditStore,
    query: ScheduledDeadLetterAuditQuery,
) -> list[ScheduledDeadLetterAudit]:
    return query.apply(store.list())


class ScheduledDeadLetterAuditAdjuster(Protocol):
    """One step of the scheduled dead letter audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledDeadLetterAudit, value: float) -> float: ...


@dataclass
class ScheduledDeadLetterAuditMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: ScheduledDeadLetterAudit, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class MinimumScheduledDeadLetterAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledDeadLetterAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapScheduledDeadLetterAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledDeadLetterAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentScheduledDeadLetterAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledDeadLetterAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledDeadLetterAuditEngine:
    """Runs the scheduled dead letter audit steps in order and keeps a trace of each."""

    steps: list[ScheduledDeadLetterAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledDeadLetterAudit) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledDeadLetterAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_dead_letter_audit_engine() -> ScheduledDeadLetterAuditEngine:
    return ScheduledDeadLetterAuditEngine(
        steps=[ScheduledDeadLetterAuditMinimumOffsetAdjuster(weight=0.11), MinimumScheduledDeadLetterAuditAdjuster(minimum=2.9), CapScheduledDeadLetterAuditAdjuster(cap=41777.0), PercentScheduledDeadLetterAuditAdjuster(percent=10.1)],
        trace=[],
        floor=2.8,
        ceiling=5150.4,
    )


@dataclass
class ScheduledDeadLetterAuditReport:
    """Totals of scheduled dead letter audits by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_scheduled_dead_letter_audit_report(
    title: str,
    items: list[ScheduledDeadLetterAudit],
    clock: Clock,
) -> ScheduledDeadLetterAuditReport:
    groups: dict[str, list[ScheduledDeadLetterAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledDeadLetterAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return ScheduledDeadLetterAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_dead_letter_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def scheduled_dead_letter_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65217.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65217.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_dead_letter_audit_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_scheduled_dead_letter_audit_code(code: str) -> str:
    """Puts a scheduled dead letter audit code in its canonical SDLA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SDLA-"):
        return clean
    return f"SDLA-{clean.replace(' ', '-')}"


def summarize_global_consumer_lag_notices_for_audit(items: list[GlobalConsumerLagNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_scheduled_dead_letter_audits_from_notice(
    items: list[GlobalConsumerLagNotice],
) -> list[ScheduledDeadLetterAudit]:
    out: list[ScheduledDeadLetterAudit] = []
    for item in items:
        derived = new_scheduled_dead_letter_audit(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_scheduled_dead_letter_audit(item: ScheduledDeadLetterAudit) -> str:
    return classify_strict_consumer_lag_entry(item.weighted_value())
