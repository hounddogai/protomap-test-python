"""Global guardrail checkpoints: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalGuardrailCheckpointStatus(StrEnum):
    """Where a global guardrail checkpoint is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalGuardrailCheckpoint:
    """A global guardrail checkpoint as the guardrail team keeps it."""

    code: str
    title: str
    version: int
    phone: str
    updated_at: int
    ratio: float
    notes: str
    job_id: str
    status: GlobalGuardrailCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalGuardrailCheckpointStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalGuardrailCheckpointStatus) -> bool:
        match self.status:
            case GlobalGuardrailCheckpointStatus.IDLE:
                return next_ == GlobalGuardrailCheckpointStatus.READY
            case GlobalGuardrailCheckpointStatus.WARMING:
                match next_:
                    case GlobalGuardrailCheckpointStatus.READY:
                        return True
                return False
            case GlobalGuardrailCheckpointStatus.READY:
                return next_ == GlobalGuardrailCheckpointStatus.DRAINING or next_ == GlobalGuardrailCheckpointStatus.STOPPED
            case GlobalGuardrailCheckpointStatus.DRAINING:
                return next_ == GlobalGuardrailCheckpointStatus.STOPPED
        return False

    def move_to(self, next_: GlobalGuardrailCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global guardrail checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'global guardrail checkpoint'} {self.code}"

    def effective_load(self) -> float:
        return round(self.ratio - float(self.version), 2)

    def copy(self) -> GlobalGuardrailCheckpoint:
        return GlobalGuardrailCheckpoint(
            code=self.code,
            title=self.title,
            version=self.version,
            phone=self.phone,
            updated_at=self.updated_at,
            ratio=self.ratio,
            notes=self.notes,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_guardrail_checkpoint(code: str, title: str) -> GlobalGuardrailCheckpoint:
    """Starts a global guardrail checkpoint in status idle."""
    return GlobalGuardrailCheckpoint(
        code=code,
        title=title,
        version=0,
        phone="",
        updated_at=0,
        ratio=0.0,
        notes="",
        job_id="",
        status=GlobalGuardrailCheckpointStatus.IDLE,
    )


class GlobalGuardrailCheckpointRule(Protocol):
    """A rule a global guardrail checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: GlobalGuardrailCheckpoint) -> list[str]: ...


@dataclass
class GlobalGuardrailCheckpointRequiredNotesRule:
    message: str

    def check(self, item: GlobalGuardrailCheckpoint) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalGuardrailCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: GlobalGuardrailCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalGuardrailCheckpointUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalGuardrailCheckpoint) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalGuardrailCheckpointRequiredPhoneRule:
    message: str

    def check(self, item: GlobalGuardrailCheckpoint) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalGuardrailCheckpointVersionRangeRule:
    min: int
    max: int

    def check(self, item: GlobalGuardrailCheckpoint) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class GlobalGuardrailCheckpointPhoneLengthRule:
    max_length: int

    def check(self, item: GlobalGuardrailCheckpoint) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalGuardrailCheckpointValidator:
    """Runs every rule of a global guardrail checkpoint."""

    rules: list[GlobalGuardrailCheckpointRule]

    def validate(self, item: GlobalGuardrailCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalGuardrailCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalGuardrailCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_guardrail_checkpoint_validator() -> GlobalGuardrailCheckpointValidator:
    return GlobalGuardrailCheckpointValidator(
        rules=[GlobalGuardrailCheckpointRequiredNotesRule(message="global guardrail checkpoint needs a value"), GlobalGuardrailCheckpointCodeLengthRule(max_length=120), GlobalGuardrailCheckpointUpdatedAtRangeRule(min=80, max=255), GlobalGuardrailCheckpointRequiredPhoneRule(message="global guardrail checkpoint needs a value"), GlobalGuardrailCheckpointVersionRangeRule(min=64, max=1000), GlobalGuardrailCheckpointPhoneLengthRule(max_length=1000)],
    )


class GlobalGuardrailCheckpointStore(Protocol):
    """Keeps global guardrail checkpoints by code."""

    def find(self, code: str) -> GlobalGuardrailCheckpoint | None: ...

    def save(self, item: GlobalGuardrailCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalGuardrailCheckpoint]: ...


@dataclass
class MemoryGlobalGuardrailCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalGuardrailCheckpoint]
    order: list[str]

    def find(self, code: str) -> GlobalGuardrailCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalGuardrailCheckpoint) -> None:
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

    def list(self) -> list[GlobalGuardrailCheckpoint]:
        out: list[GlobalGuardrailCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_guardrail_checkpoint_store() -> GlobalGuardrailCheckpointStore:
    return MemoryGlobalGuardrailCheckpointStore(items={}, order=[])


@dataclass
class CachedGlobalGuardrailCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalGuardrailCheckpointStore
    entries: dict[str, GlobalGuardrailCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalGuardrailCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalGuardrailCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalGuardrailCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalGuardrailCheckpoint]:
        return self.inner.list()


def new_cached_global_guardrail_checkpoint_store(
    inner: MemoryGlobalGuardrailCheckpointStore,
    ttl: int,
    clock: Clock,
) -> GlobalGuardrailCheckpointStore:
    return CachedGlobalGuardrailCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalGuardrailCheckpointQuery:
    """Selects global guardrail checkpoints. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalGuardrailCheckpoint) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalGuardrailCheckpoint]) -> list[GlobalGuardrailCheckpoint]:
        matched: list[GlobalGuardrailCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_guardrail_checkpoints(
    store: GlobalGuardrailCheckpointStore,
    query: GlobalGuardrailCheckpointQuery,
) -> list[GlobalGuardrailCheckpoint]:
    return query.apply(store.list())


class GlobalGuardrailCheckpointModifier(Protocol):
    """One step of the global guardrail checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalGuardrailCheckpoint, value: float) -> float: ...


@dataclass
class FlaggedGlobalGuardrailCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalGuardrailCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlobalGuardrailCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalGuardrailCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingGlobalGuardrailCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalGuardrailCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentGlobalGuardrailCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalGuardrailCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalGuardrailCheckpointEngine:
    """Runs the global guardrail checkpoint steps in order and keeps a trace of each."""

    steps: list[GlobalGuardrailCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalGuardrailCheckpoint) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[GlobalGuardrailCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_guardrail_checkpoint_engine(flags: Registry) -> GlobalGuardrailCheckpointEngine:
    return GlobalGuardrailCheckpointEngine(
        steps=[FlaggedGlobalGuardrailCheckpointAdjuster(flags=flags, flag="global-guardrail-checkpoint-lenient", percent=4.3), TieredGlobalGuardrailCheckpointAdjuster(bounds=[968.0, 4950.0, 8987.0, 9387.0], rates=[0.86, 1.09, 1.06, 1.12]), RoundingGlobalGuardrailCheckpointAdjuster(step=5.0), PercentGlobalGuardrailCheckpointAdjuster(percent=14.9)],
        trace=[],
        floor=0.1,
        ceiling=52013.6,
    )


@dataclass
class GlobalGuardrailCheckpointReport:
    """Totals of global guardrail checkpoints by title."""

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


def build_global_guardrail_checkpoint_report(
    title: str,
    items: list[GlobalGuardrailCheckpoint],
    clock: Clock,
) -> GlobalGuardrailCheckpointReport:
    groups: dict[str, list[GlobalGuardrailCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalGuardrailCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return GlobalGuardrailCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_global_guardrail_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-guardrail-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def global_guardrail_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83353.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83353.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_guardrail_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
