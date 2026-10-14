"""Global classification audits: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalClassificationAuditStatus(StrEnum):
    """Where a global classification audit is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalClassificationAudit:
    """The record of a global classification audit and its current status."""

    code: str
    name: str
    summary: str
    batch_size: int
    ratio: float
    phone: str
    window_days: int
    status: GlobalClassificationAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalClassificationAuditStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalClassificationAuditStatus) -> bool:
        match self.status:
            case GlobalClassificationAuditStatus.IDLE:
                match next_:
                    case GlobalClassificationAuditStatus.STOPPED:
                        return True
                return False
            case GlobalClassificationAuditStatus.WARMING:
                match next_:
                    case GlobalClassificationAuditStatus.STOPPED:
                        return True
                return False
            case GlobalClassificationAuditStatus.READY:
                match next_:
                    case GlobalClassificationAuditStatus.DRAINING | GlobalClassificationAuditStatus.STOPPED:
                        return True
                return False
            case GlobalClassificationAuditStatus.DRAINING:
                match next_:
                    case GlobalClassificationAuditStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalClassificationAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global classification audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_value(self) -> float:
        return round(float(self.window_days) - float(self.batch_size), 2)

    def copy(self) -> GlobalClassificationAudit:
        return GlobalClassificationAudit(
            code=self.code,
            name=self.name,
            summary=self.summary,
            batch_size=self.batch_size,
            ratio=self.ratio,
            phone=self.phone,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_classification_audit(code: str, name: str) -> GlobalClassificationAudit:
    """Starts a global classification audit in status idle."""
    return GlobalClassificationAudit(
        code=code,
        name=name,
        summary="",
        batch_size=0,
        ratio=0.0,
        phone="",
        window_days=0,
        status=GlobalClassificationAuditStatus.IDLE,
    )


class GlobalClassificationAuditRule(Protocol):
    """A rule a global classification audit must pass. Check returns its problems, or none."""

    def check(self, item: GlobalClassificationAudit) -> list[str]: ...


@dataclass
class GlobalClassificationAuditBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: GlobalClassificationAudit) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class GlobalClassificationAuditSummaryLengthRule:
    max_length: int

    def check(self, item: GlobalClassificationAudit) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalClassificationAuditNameLengthRule:
    max_length: int

    def check(self, item: GlobalClassificationAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalClassificationAuditValidator:
    """Runs every rule of a global classification audit."""

    rules: list[GlobalClassificationAuditRule]

    def validate(self, item: GlobalClassificationAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalClassificationAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalClassificationAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_classification_audit_validator() -> GlobalClassificationAuditValidator:
    return GlobalClassificationAuditValidator(
        rules=[GlobalClassificationAuditBatchSizeRangeRule(min=80, max=1000), GlobalClassificationAuditSummaryLengthRule(max_length=32), GlobalClassificationAuditNameLengthRule(max_length=16)],
    )


class GlobalClassificationAuditStore(Protocol):
    """Keeps global classification audits by code."""

    def find(self, code: str) -> GlobalClassificationAudit | None: ...

    def save(self, item: GlobalClassificationAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalClassificationAudit]: ...


@dataclass
class MemoryGlobalClassificationAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalClassificationAudit]
    order: list[str]

    def find(self, code: str) -> GlobalClassificationAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalClassificationAudit) -> None:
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

    def list(self) -> list[GlobalClassificationAudit]:
        out: list[GlobalClassificationAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_classification_audit_store() -> GlobalClassificationAuditStore:
    return MemoryGlobalClassificationAuditStore(items={}, order=[])


@dataclass
class CachedGlobalClassificationAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalClassificationAuditStore
    entries: dict[str, GlobalClassificationAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalClassificationAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalClassificationAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalClassificationAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalClassificationAudit]:
        return self.inner.list()


def new_cached_global_classification_audit_store(
    inner: MemoryGlobalClassificationAuditStore,
    ttl: int,
    clock: Clock,
) -> GlobalClassificationAuditStore:
    return CachedGlobalClassificationAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalClassificationAuditQuery:
    """Selects global classification audits. Empty fields match all."""

    name: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalClassificationAudit) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalClassificationAudit]) -> list[GlobalClassificationAudit]:
        matched: list[GlobalClassificationAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_classification_audits(
    store: GlobalClassificationAuditStore,
    query: GlobalClassificationAuditQuery,
) -> list[GlobalClassificationAudit]:
    return query.apply(store.list())


class GlobalClassificationAuditStep(Protocol):
    """One step of the global classification audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalClassificationAudit, value: float) -> float: ...


@dataclass
class GlobalClassificationAuditWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: GlobalClassificationAudit, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class FlaggedGlobalClassificationAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalClassificationAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameGlobalClassificationAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GlobalClassificationAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalClassificationAuditEngine:
    """Runs the global classification audit steps in order and keeps a trace of each."""

    steps: list[GlobalClassificationAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalClassificationAudit) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalClassificationAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_classification_audit_engine(flags: Registry) -> GlobalClassificationAuditEngine:
    return GlobalClassificationAuditEngine(
        steps=[GlobalClassificationAuditWindowDaysOffsetAdjuster(weight=0.33), FlaggedGlobalClassificationAuditAdjuster(flags=flags, flag="global-classification-audit-global", percent=6.3), NameGlobalClassificationAuditAdjuster(factors={"retail": 1.21, "central": 1.15, "north": 1.1})],
        trace=[],
        floor=4.9,
        ceiling=93768.4,
    )


@dataclass
class GlobalClassificationAuditReport:
    """Totals of global classification audits by name."""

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


def build_global_classification_audit_report(
    title: str,
    items: list[GlobalClassificationAudit],
    clock: Clock,
) -> GlobalClassificationAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalClassificationAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalClassificationAuditService:
    """Moves global classification audits through their life cycle and keeps a journal of what it did."""

    store: GlobalClassificationAuditStore
    validator: GlobalClassificationAuditValidator
    clock: Clock
    journal: list[str]
    engine: GlobalClassificationAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global classification audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalClassificationAuditStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global classification audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalClassificationAuditStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global classification audit {code} not found")
        result = self.engine.price(item)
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


def new_global_classification_audit_service(
    store: GlobalClassificationAuditStore,
    clock: Clock,
    flags: Registry,
) -> GlobalClassificationAuditService:
    return GlobalClassificationAuditService(
        store=store,
        validator=default_global_classification_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_global_classification_audit_engine(flags),
    )


def global_classification_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56919.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56919.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_global_classification_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_classification_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
