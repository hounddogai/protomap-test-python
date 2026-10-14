"""Tiered expectation audits: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.strict_profile_item.adaptive_profile_item import AdaptiveProfileItem
from acme_data.domains.quality.profile.strict_profile_item.weighted_profile_audit import (
    classify_weighted_profile_audit,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredExpectationAuditStatus(StrEnum):
    """Where a tiered expectation audit is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredExpectationAudit:
    """A tiered expectation audit as the expectation team keeps it."""

    code: str
    title: str
    discount: float
    grace_days: int
    budget: float
    batch_size: int
    partition: str
    channel: str
    amount: float
    duration_minutes: int
    model_id: str
    status: TieredExpectationAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredExpectationAuditStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredExpectationAuditStatus) -> bool:
        match self.status:
            case TieredExpectationAuditStatus.OPEN:
                return next_ == TieredExpectationAuditStatus.REOPENED or next_ == TieredExpectationAuditStatus.ARCHIVED
            case TieredExpectationAuditStatus.IN_REVIEW:
                match next_:
                    case TieredExpectationAuditStatus.ARCHIVED:
                        return True
                return False
            case TieredExpectationAuditStatus.RESOLVED:
                return next_ == TieredExpectationAuditStatus.ARCHIVED
            case TieredExpectationAuditStatus.REOPENED:
                match next_:
                    case TieredExpectationAuditStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredExpectationAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered expectation audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_volume(self) -> float:
        return round(float(self.grace_days) + self.amount, 2)

    def copy(self) -> TieredExpectationAudit:
        return TieredExpectationAudit(
            code=self.code,
            title=self.title,
            discount=self.discount,
            grace_days=self.grace_days,
            budget=self.budget,
            batch_size=self.batch_size,
            partition=self.partition,
            channel=self.channel,
            amount=self.amount,
            duration_minutes=self.duration_minutes,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_tiered_expectation_audit(code: str, title: str) -> TieredExpectationAudit:
    """Starts a tiered expectation audit in status open."""
    return TieredExpectationAudit(
        code=code,
        title=title,
        discount=0.0,
        grace_days=0,
        budget=0.0,
        batch_size=0,
        partition="",
        channel="",
        amount=0.0,
        duration_minutes=0,
        model_id="",
        status=TieredExpectationAuditStatus.OPEN,
    )


class TieredExpectationAuditRule(Protocol):
    """A rule a tiered expectation audit must pass. Check returns its problems, or none."""

    def check(self, item: TieredExpectationAudit) -> list[str]: ...


@dataclass
class TieredExpectationAuditChannelLengthRule:
    max_length: int

    def check(self, item: TieredExpectationAudit) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredExpectationAuditPartitionLengthRule:
    max_length: int

    def check(self, item: TieredExpectationAudit) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredExpectationAuditCodePrefixRule:
    prefix: str

    def check(self, item: TieredExpectationAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredExpectationAuditGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: TieredExpectationAudit) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class TieredExpectationAuditValidator:
    """Runs every rule of a tiered expectation audit."""

    rules: list[TieredExpectationAuditRule]

    def validate(self, item: TieredExpectationAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredExpectationAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredExpectationAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_expectation_audit_validator() -> TieredExpectationAuditValidator:
    return TieredExpectationAuditValidator(
        rules=[TieredExpectationAuditChannelLengthRule(max_length=32), TieredExpectationAuditPartitionLengthRule(max_length=1000), TieredExpectationAuditCodePrefixRule(prefix="ACM"), TieredExpectationAuditGraceDaysRangeRule(min=16, max=80)],
    )


class TieredExpectationAuditStore(Protocol):
    """Keeps tiered expectation audits by code."""

    def find(self, code: str) -> TieredExpectationAudit | None: ...

    def save(self, item: TieredExpectationAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredExpectationAudit]: ...


@dataclass
class MemoryTieredExpectationAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredExpectationAudit]
    order: list[str]

    def find(self, code: str) -> TieredExpectationAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredExpectationAudit) -> None:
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

    def list(self) -> list[TieredExpectationAudit]:
        out: list[TieredExpectationAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_expectation_audit_store() -> TieredExpectationAuditStore:
    return MemoryTieredExpectationAuditStore(items={}, order=[])


@dataclass
class CachedTieredExpectationAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredExpectationAuditStore
    entries: dict[str, TieredExpectationAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredExpectationAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredExpectationAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredExpectationAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredExpectationAudit]:
        return self.inner.list()


def new_cached_tiered_expectation_audit_store(
    inner: MemoryTieredExpectationAuditStore,
    ttl: int,
    clock: Clock,
) -> TieredExpectationAuditStore:
    return CachedTieredExpectationAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredExpectationAuditQuery:
    """Selects tiered expectation audits. Empty fields match all."""

    channel: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredExpectationAudit) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredExpectationAudit]) -> list[TieredExpectationAudit]:
        matched: list[TieredExpectationAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_expectation_audits(
    store: TieredExpectationAuditStore,
    query: TieredExpectationAuditQuery,
) -> list[TieredExpectationAudit]:
    return query.apply(store.list())


class TieredExpectationAuditAdjuster(Protocol):
    """One step of the tiered expectation audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredExpectationAudit, value: float) -> float: ...


@dataclass
class CapTieredExpectationAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredExpectationAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelTieredExpectationAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: TieredExpectationAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredTieredExpectationAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredExpectationAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredExpectationAuditEngine:
    """Runs the tiered expectation audit steps in order and keeps a trace of each."""

    steps: list[TieredExpectationAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredExpectationAudit) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredExpectationAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_expectation_audit_engine() -> TieredExpectationAuditEngine:
    return TieredExpectationAuditEngine(
        steps=[CapTieredExpectationAuditAdjuster(cap=11208.0), ChannelTieredExpectationAuditAdjuster(factors={"central": 0.81, "east": 0.91}), TieredTieredExpectationAuditAdjuster(bounds=[2880.0, 2923.0, 8153.0, 8702.0], rates=[1.17, 1.07, 0.83, 1.07])],
        trace=[],
        floor=4.1,
        ceiling=91099.8,
    )


@dataclass
class TieredExpectationAuditReport:
    """Totals of tiered expectation audits by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_tiered_expectation_audit_report(
    title: str,
    items: list[TieredExpectationAudit],
    clock: Clock,
) -> TieredExpectationAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return TieredExpectationAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredExpectationAuditManager:
    """Moves tiered expectation audits through their life cycle and keeps a journal of what it did."""

    store: TieredExpectationAuditStore
    validator: TieredExpectationAuditValidator
    clock: Clock
    journal: list[str]
    engine: TieredExpectationAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered expectation audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredExpectationAuditStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered expectation audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredExpectationAuditStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered expectation audit {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_tiered_expectation_audit_manager(
    store: TieredExpectationAuditStore,
    clock: Clock,
) -> TieredExpectationAuditManager:
    return TieredExpectationAuditManager(
        store=store,
        validator=default_tiered_expectation_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_expectation_audit_engine(),
    )


def classify_tiered_expectation_audit(score: float) -> str:
    """Names the band a tiered expectation audit score falls in."""
    if score < 28.0:
        return "medium"
    if score < 66.5:
        return "elevated"
    if score < 85.4:
        return "critical"
    return "ok"


def probe_tiered_expectation_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-expectation-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_expectation_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14880.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14880.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_tiered_expectation_audit_code(code: str) -> str:
    """Puts a tiered expectation audit code in its canonical TEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TEA-"):
        return clean
    return f"TEA-{clean.replace(' ', '-')}"


def summarize_adaptive_profile_items_for_audit(items: list[AdaptiveProfileItem]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_tiered_expectation_audits_from_item(items: list[AdaptiveProfileItem]) -> list[TieredExpectationAudit]:
    out: list[TieredExpectationAudit] = []
    for item in items:
        derived = new_tiered_expectation_audit(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_tiered_expectation_audit(item: TieredExpectationAudit) -> str:
    return classify_weighted_profile_audit(item.projected_volume())
