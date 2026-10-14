"""Pending replay exceptions: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingReplayExceptionStatus(StrEnum):
    """Where a pending replay exception is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingReplayException:
    """A pending replay exception as the replay team keeps it."""

    code: str
    name: str
    null_ratio: float
    grace_days: int
    model_id: str
    watermark: int
    status: PendingReplayExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingReplayExceptionStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingReplayExceptionStatus) -> bool:
        match self.status:
            case PendingReplayExceptionStatus.IDLE:
                match next_:
                    case PendingReplayExceptionStatus.READY | PendingReplayExceptionStatus.DRAINING:
                        return True
                return False
            case PendingReplayExceptionStatus.WARMING:
                return next_ == PendingReplayExceptionStatus.READY
            case PendingReplayExceptionStatus.READY:
                match next_:
                    case PendingReplayExceptionStatus.DRAINING | PendingReplayExceptionStatus.STOPPED:
                        return True
                return False
            case PendingReplayExceptionStatus.DRAINING:
                return next_ == PendingReplayExceptionStatus.STOPPED
        return False

    def move_to(self, next_: PendingReplayExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending replay exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_exposure(self) -> float:
        return round(float(self.watermark) - self.null_ratio, 2)

    def copy(self) -> PendingReplayException:
        return PendingReplayException(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            grace_days=self.grace_days,
            model_id=self.model_id,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_replay_exception(code: str, name: str) -> PendingReplayException:
    """Starts a pending replay exception in status idle."""
    return PendingReplayException(
        code=code,
        name=name,
        null_ratio=0.0,
        grace_days=0,
        model_id="",
        watermark=0,
        status=PendingReplayExceptionStatus.IDLE,
    )


class PendingReplayExceptionRule(Protocol):
    """A rule a pending replay exception must pass. Check returns its problems, or none."""

    def check(self, item: PendingReplayException) -> list[str]: ...


@dataclass
class PendingReplayExceptionWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: PendingReplayException) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingReplayExceptionRequiredCodeRule:
    message: str

    def check(self, item: PendingReplayException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingReplayExceptionGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: PendingReplayException) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class PendingReplayExceptionValidator:
    """Runs every rule of a pending replay exception."""

    rules: list[PendingReplayExceptionRule]

    def validate(self, item: PendingReplayException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingReplayException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingReplayException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_replay_exception_validator() -> PendingReplayExceptionValidator:
    return PendingReplayExceptionValidator(
        rules=[PendingReplayExceptionWatermarkRangeRule(min=1000, max=1000), PendingReplayExceptionRequiredCodeRule(message="pending replay exception needs a value"), PendingReplayExceptionGraceDaysRangeRule(min=120, max=86400)],
    )


class PendingReplayExceptionStore(Protocol):
    """Keeps pending replay exceptions by code."""

    def find(self, code: str) -> PendingReplayException | None: ...

    def save(self, item: PendingReplayException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingReplayException]: ...


@dataclass
class MemoryPendingReplayExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingReplayException]
    order: list[str]

    def find(self, code: str) -> PendingReplayException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingReplayException) -> None:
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

    def list(self) -> list[PendingReplayException]:
        out: list[PendingReplayException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_replay_exception_store() -> PendingReplayExceptionStore:
    return MemoryPendingReplayExceptionStore(items={}, order=[])


@dataclass
class CachedPendingReplayExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingReplayExceptionStore
    entries: dict[str, PendingReplayException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingReplayException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingReplayException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingReplayException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingReplayException]:
        return self.inner.list()


def new_cached_pending_replay_exception_store(
    inner: MemoryPendingReplayExceptionStore,
    ttl: int,
    clock: Clock,
) -> PendingReplayExceptionStore:
    return CachedPendingReplayExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingReplayExceptionQuery:
    """Selects pending replay exceptions. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingReplayException) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingReplayException]) -> list[PendingReplayException]:
        matched: list[PendingReplayException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_replay_exceptions(
    store: PendingReplayExceptionStore,
    query: PendingReplayExceptionQuery,
) -> list[PendingReplayException]:
    return query.apply(store.list())


class PendingReplayExceptionAdjuster(Protocol):
    """One step of the pending replay exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingReplayException, value: float) -> float: ...


@dataclass
class RoundingPendingReplayExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingReplayException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPendingReplayExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingReplayException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NamePendingReplayExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PendingReplayException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingReplayExceptionEngine:
    """Runs the pending replay exception steps in order and keeps a trace of each."""

    steps: list[PendingReplayExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingReplayException) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[PendingReplayException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_replay_exception_engine() -> PendingReplayExceptionEngine:
    return PendingReplayExceptionEngine(
        steps=[RoundingPendingReplayExceptionAdjuster(step=0.1), CapPendingReplayExceptionAdjuster(cap=20770.0), NamePendingReplayExceptionAdjuster(factors={"central": 0.96, "retail": 1.36, "east": 1.09})],
        trace=[],
        floor=1.0,
        ceiling=59688.6,
    )


@dataclass
class PendingReplayExceptionReport:
    """Totals of pending replay exceptions by name."""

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


def build_pending_replay_exception_report(
    title: str,
    items: list[PendingReplayException],
    clock: Clock,
) -> PendingReplayExceptionReport:
    groups: dict[str, list[PendingReplayException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingReplayException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return PendingReplayExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingReplayExceptionDesk:
    """Moves pending replay exceptions through their life cycle and keeps a journal of what it did."""

    store: PendingReplayExceptionStore
    validator: PendingReplayExceptionValidator
    clock: Clock
    journal: list[str]
    engine: PendingReplayExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending replay exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingReplayExceptionStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending replay exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingReplayExceptionStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending replay exception {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_pending_replay_exception_desk(
    store: PendingReplayExceptionStore,
    clock: Clock,
) -> PendingReplayExceptionDesk:
    return PendingReplayExceptionDesk(
        store=store,
        validator=default_pending_replay_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_replay_exception_engine(),
    )


def classify_pending_replay_exception(score: float) -> str:
    """Names the band a pending replay exception score falls in."""
    if score < 33.1:
        return "medium"
    if score < 67.0:
        return "low"
    return "watch"


def pending_replay_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 10172.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 10172.0:
            break
        spent += amount
        accepted += 1
    return accepted
