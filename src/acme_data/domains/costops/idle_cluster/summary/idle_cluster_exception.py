"""Idle cluster exceptions: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IdleClusterExceptionStatus(StrEnum):
    """Where a idle cluster exception is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class IdleClusterException:
    """A idle cluster exception. Its code is unique within a tenant."""

    code: str
    label: str
    null_ratio: float
    grace_days: int
    segment: str
    budget: float
    status: IdleClusterExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterExceptionStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterExceptionStatus) -> bool:
        match self.status:
            case IdleClusterExceptionStatus.PLANNED:
                match next_:
                    case IdleClusterExceptionStatus.SCHEDULED:
                        return True
                return False
            case IdleClusterExceptionStatus.SCHEDULED:
                return next_ == IdleClusterExceptionStatus.IN_PROGRESS or next_ == IdleClusterExceptionStatus.COMPLETED
            case IdleClusterExceptionStatus.IN_PROGRESS:
                match next_:
                    case IdleClusterExceptionStatus.COMPLETED | IdleClusterExceptionStatus.CANCELLED:
                        return True
                return False
            case IdleClusterExceptionStatus.COMPLETED:
                match next_:
                    case IdleClusterExceptionStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_exposure(self) -> float:
        return round(self.null_ratio + float(self.grace_days), 2)

    def copy(self) -> IdleClusterException:
        return IdleClusterException(
            code=self.code,
            label=self.label,
            null_ratio=self.null_ratio,
            grace_days=self.grace_days,
            segment=self.segment,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_idle_cluster_exception(code: str, label: str) -> IdleClusterException:
    """Starts a idle cluster exception in status planned."""
    return IdleClusterException(
        code=code,
        label=label,
        null_ratio=0.0,
        grace_days=0,
        segment="",
        budget=0.0,
        status=IdleClusterExceptionStatus.PLANNED,
    )


class IdleClusterExceptionRule(Protocol):
    """A rule a idle cluster exception must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterException) -> list[str]: ...


@dataclass
class IdleClusterExceptionSegmentLengthRule:
    max_length: int

    def check(self, item: IdleClusterException) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterExceptionRequiredLabelRule:
    message: str

    def check(self, item: IdleClusterException) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterExceptionCodePrefixRule:
    prefix: str

    def check(self, item: IdleClusterException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IdleClusterExceptionCodeLengthRule:
    max_length: int

    def check(self, item: IdleClusterException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterExceptionValidator:
    """Runs every rule of a idle cluster exception."""

    rules: list[IdleClusterExceptionRule]

    def validate(self, item: IdleClusterException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_exception_validator() -> IdleClusterExceptionValidator:
    return IdleClusterExceptionValidator(
        rules=[IdleClusterExceptionSegmentLengthRule(max_length=3600), IdleClusterExceptionRequiredLabelRule(message="idle cluster exception needs this field"), IdleClusterExceptionCodePrefixRule(prefix="REF"), IdleClusterExceptionCodeLengthRule(max_length=86400)],
    )


class IdleClusterExceptionStore(Protocol):
    """Keeps idle cluster exceptions by code."""

    def find(self, code: str) -> IdleClusterException | None: ...

    def save(self, item: IdleClusterException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterException]: ...


@dataclass
class MemoryIdleClusterExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterException]
    order: list[str]

    def find(self, code: str) -> IdleClusterException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterException) -> None:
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

    def list(self) -> list[IdleClusterException]:
        out: list[IdleClusterException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_exception_store() -> IdleClusterExceptionStore:
    return MemoryIdleClusterExceptionStore(items={}, order=[])


@dataclass
class CachedIdleClusterExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterExceptionStore
    entries: dict[str, IdleClusterException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterException]:
        return self.inner.list()


def new_cached_idle_cluster_exception_store(
    inner: MemoryIdleClusterExceptionStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterExceptionStore:
    return CachedIdleClusterExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IdleClusterExceptionQuery:
    """Selects idle cluster exceptions. Empty fields match all."""

    segment: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterException) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterException]) -> list[IdleClusterException]:
        matched: list[IdleClusterException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_exceptions(
    store: IdleClusterExceptionStore,
    query: IdleClusterExceptionQuery,
) -> list[IdleClusterException]:
    return query.apply(store.list())


class IdleClusterExceptionStep(Protocol):
    """One step of the idle cluster exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterException, value: float) -> float: ...


@dataclass
class PercentIdleClusterExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IdleClusterException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedIdleClusterExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IdleClusterException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentIdleClusterExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: IdleClusterException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingIdleClusterExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IdleClusterException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class IdleClusterExceptionGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: IdleClusterException, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class IdleClusterExceptionEngine:
    """Runs the idle cluster exception steps in order and keeps a trace of each."""

    steps: list[IdleClusterExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: IdleClusterException) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IdleClusterException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_idle_cluster_exception_engine(flags: Registry) -> IdleClusterExceptionEngine:
    return IdleClusterExceptionEngine(
        steps=[PercentIdleClusterExceptionAdjuster(percent=22.0), FlaggedIdleClusterExceptionAdjuster(flags=flags, flag="idle-cluster-exception-legacy", percent=2.0), SegmentIdleClusterExceptionAdjuster(factors={"east": 0.98}), RoundingIdleClusterExceptionAdjuster(step=0.05), IdleClusterExceptionGraceDaysOffsetAdjuster(weight=0.28)],
        trace=[],
        floor=1.2,
        ceiling=41961.1,
    )


@dataclass
class IdleClusterExceptionReport:
    """Totals of idle cluster exceptions by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_idle_cluster_exception_report(
    title: str,
    items: list[IdleClusterException],
    clock: Clock,
) -> IdleClusterExceptionReport:
    groups: dict[str, list[IdleClusterException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IdleClusterException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return IdleClusterExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IdleClusterExceptionService:
    """Moves idle cluster exceptions through their life cycle and keeps a journal of what it did."""

    store: IdleClusterExceptionStore
    validator: IdleClusterExceptionValidator
    clock: Clock
    journal: list[str]
    engine: IdleClusterExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterExceptionStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterExceptionStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster exception {code} not found")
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


def new_idle_cluster_exception_service(
    store: IdleClusterExceptionStore,
    clock: Clock,
    flags: Registry,
) -> IdleClusterExceptionService:
    return IdleClusterExceptionService(
        store=store,
        validator=default_idle_cluster_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_idle_cluster_exception_engine(flags),
    )


def idle_cluster_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96848.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96848.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_idle_cluster_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
