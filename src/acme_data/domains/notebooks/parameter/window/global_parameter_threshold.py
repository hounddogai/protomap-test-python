"""Global parameter thresholds: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalParameterThresholdStatus(StrEnum):
    """Where a global parameter threshold is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalParameterThreshold:
    """A global parameter threshold as the parameter team keeps it."""

    code: str
    name: str
    score: float
    attempts: int
    floor_value: float
    unit: str
    threshold: float
    priority: int
    created_at: int
    job_id: str
    status: GlobalParameterThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalParameterThresholdStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalParameterThresholdStatus) -> bool:
        match self.status:
            case GlobalParameterThresholdStatus.REQUESTED:
                match next_:
                    case GlobalParameterThresholdStatus.REVOKED:
                        return True
                return False
            case GlobalParameterThresholdStatus.GRANTED:
                return next_ == GlobalParameterThresholdStatus.REVOKED or next_ == GlobalParameterThresholdStatus.EXPIRED
            case GlobalParameterThresholdStatus.REVOKED:
                return next_ == GlobalParameterThresholdStatus.EXPIRED
        return False

    def move_to(self, next_: GlobalParameterThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global parameter threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'global parameter threshold'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.floor_value * float(self.priority), 2)

    def copy(self) -> GlobalParameterThreshold:
        return GlobalParameterThreshold(
            code=self.code,
            name=self.name,
            score=self.score,
            attempts=self.attempts,
            floor_value=self.floor_value,
            unit=self.unit,
            threshold=self.threshold,
            priority=self.priority,
            created_at=self.created_at,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_global_parameter_threshold(code: str, name: str) -> GlobalParameterThreshold:
    """Starts a global parameter threshold in status requested."""
    return GlobalParameterThreshold(
        code=code,
        name=name,
        score=0.0,
        attempts=0,
        floor_value=0.0,
        unit="",
        threshold=0.0,
        priority=0,
        created_at=0,
        job_id="",
        status=GlobalParameterThresholdStatus.REQUESTED,
    )


class GlobalParameterThresholdRule(Protocol):
    """A rule a global parameter threshold must pass. Check returns its problems, or none."""

    def check(self, item: GlobalParameterThreshold) -> list[str]: ...


@dataclass
class GlobalParameterThresholdRequiredJobIdRule:
    message: str

    def check(self, item: GlobalParameterThreshold) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalParameterThresholdFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: GlobalParameterThreshold) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class GlobalParameterThresholdRequiredNameRule:
    message: str

    def check(self, item: GlobalParameterThreshold) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalParameterThresholdRequiredCodeRule:
    message: str

    def check(self, item: GlobalParameterThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalParameterThresholdThresholdRangeRule:
    min: float
    max: float

    def check(self, item: GlobalParameterThreshold) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class GlobalParameterThresholdNameLengthRule:
    max_length: int

    def check(self, item: GlobalParameterThreshold) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalParameterThresholdValidator:
    """Runs every rule of a global parameter threshold."""

    rules: list[GlobalParameterThresholdRule]

    def validate(self, item: GlobalParameterThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalParameterThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalParameterThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_parameter_threshold_validator() -> GlobalParameterThresholdValidator:
    return GlobalParameterThresholdValidator(
        rules=[GlobalParameterThresholdRequiredJobIdRule(message="global parameter threshold needs a value"), GlobalParameterThresholdFloorValueRangeRule(min=6.8, max=3203.6), GlobalParameterThresholdRequiredNameRule(message="global parameter threshold needs this field"), GlobalParameterThresholdRequiredCodeRule(message="global parameter threshold needs an entry"), GlobalParameterThresholdThresholdRangeRule(min=8.3, max=1013.8), GlobalParameterThresholdNameLengthRule(max_length=64)],
    )


class GlobalParameterThresholdStore(Protocol):
    """Keeps global parameter thresholds by code."""

    def find(self, code: str) -> GlobalParameterThreshold | None: ...

    def save(self, item: GlobalParameterThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalParameterThreshold]: ...


@dataclass
class MemoryGlobalParameterThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalParameterThreshold]
    order: list[str]

    def find(self, code: str) -> GlobalParameterThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalParameterThreshold) -> None:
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

    def list(self) -> list[GlobalParameterThreshold]:
        out: list[GlobalParameterThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_parameter_threshold_store() -> GlobalParameterThresholdStore:
    return MemoryGlobalParameterThresholdStore(items={}, order=[])


@dataclass
class CachedGlobalParameterThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalParameterThresholdStore
    entries: dict[str, GlobalParameterThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalParameterThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalParameterThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalParameterThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalParameterThreshold]:
        return self.inner.list()


def new_cached_global_parameter_threshold_store(
    inner: MemoryGlobalParameterThresholdStore,
    ttl: int,
    clock: Clock,
) -> GlobalParameterThresholdStore:
    return CachedGlobalParameterThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalParameterThresholdQuery:
    """Selects global parameter thresholds. Empty fields match all."""

    unit: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalParameterThreshold) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalParameterThreshold]) -> list[GlobalParameterThreshold]:
        matched: list[GlobalParameterThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_parameter_thresholds(
    store: GlobalParameterThresholdStore,
    query: GlobalParameterThresholdQuery,
) -> list[GlobalParameterThreshold]:
    return query.apply(store.list())


class GlobalParameterThresholdFactor(Protocol):
    """One step of the global parameter threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalParameterThreshold, value: float) -> float: ...


@dataclass
class MinimumGlobalParameterThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalParameterThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingGlobalParameterThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalParameterThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapGlobalParameterThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalParameterThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalParameterThresholdPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: GlobalParameterThreshold, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class GlobalParameterThresholdEngine:
    """Runs the global parameter threshold steps in order and keeps a trace of each."""

    steps: list[GlobalParameterThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalParameterThreshold) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[GlobalParameterThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_parameter_threshold_engine() -> GlobalParameterThresholdEngine:
    return GlobalParameterThresholdEngine(
        steps=[MinimumGlobalParameterThresholdAdjuster(minimum=7.8), RoundingGlobalParameterThresholdAdjuster(step=0.05), CapGlobalParameterThresholdAdjuster(cap=14202.0), GlobalParameterThresholdPriorityOffsetAdjuster(weight=1.54)],
        trace=[],
        floor=1.7,
        ceiling=26459.5,
    )


@dataclass
class GlobalParameterThresholdReport:
    """Totals of global parameter thresholds by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_global_parameter_threshold_report(
    title: str,
    items: list[GlobalParameterThreshold],
    clock: Clock,
) -> GlobalParameterThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return GlobalParameterThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalParameterThresholdManager:
    """Moves global parameter thresholds through their life cycle and keeps a journal of what it did."""

    store: GlobalParameterThresholdStore
    validator: GlobalParameterThresholdValidator
    clock: Clock
    journal: list[str]
    engine: GlobalParameterThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global parameter threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalParameterThresholdStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global parameter threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalParameterThresholdStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global parameter threshold {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_parameter_threshold_manager(
    store: GlobalParameterThresholdStore,
    clock: Clock,
) -> GlobalParameterThresholdManager:
    return GlobalParameterThresholdManager(
        store=store,
        validator=default_global_parameter_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_global_parameter_threshold_engine(),
    )


def global_parameter_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def probe_global_parameter_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-parameter-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_global_parameter_threshold(score: float) -> str:
    """Names the band a global parameter threshold score falls in."""
    if score < 37.3:
        return "elevated"
    if score < 71.6:
        return "ok"
    if score < 79.4:
        return "medium"
    return "watch"


def merge_global_parameter_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
