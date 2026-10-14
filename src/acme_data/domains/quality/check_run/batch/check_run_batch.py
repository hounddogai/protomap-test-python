"""Check run batches: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class CheckRunBatchStatus(StrEnum):
    """Where a check run batch is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CheckRunBatch:
    """A check run batch. Its code is unique within a tenant."""

    code: str
    label: str
    job_id: str
    priority: int
    window_days: int
    visible: bool
    limit: int
    status: CheckRunBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunBatchStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CheckRunBatchStatus) -> bool:
        match self.status:
            case CheckRunBatchStatus.IDLE:
                return next_ == CheckRunBatchStatus.READY or next_ == CheckRunBatchStatus.DRAINING
            case CheckRunBatchStatus.WARMING:
                match next_:
                    case CheckRunBatchStatus.READY | CheckRunBatchStatus.DRAINING:
                        return True
                return False
            case CheckRunBatchStatus.READY:
                return next_ == CheckRunBatchStatus.STOPPED
            case CheckRunBatchStatus.DRAINING:
                match next_:
                    case CheckRunBatchStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CheckRunBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_exposure(self) -> float:
        return round(float(self.window_days) - float(self.limit), 2)

    def copy(self) -> CheckRunBatch:
        return CheckRunBatch(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            priority=self.priority,
            window_days=self.window_days,
            visible=self.visible,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_check_run_batch(code: str, label: str) -> CheckRunBatch:
    """Starts a check run batch in status idle."""
    return CheckRunBatch(
        code=code,
        label=label,
        job_id="",
        priority=0,
        window_days=0,
        visible=False,
        limit=0,
        status=CheckRunBatchStatus.IDLE,
    )


class CheckRunBatchRule(Protocol):
    """A rule a check run batch must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunBatch) -> list[str]: ...


@dataclass
class CheckRunBatchJobIdLengthRule:
    max_length: int

    def check(self, item: CheckRunBatch) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunBatchCodeLengthRule:
    max_length: int

    def check(self, item: CheckRunBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunBatchAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: CheckRunBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is too long"]
        return []


@dataclass
class CheckRunBatchCodePrefixRule:
    prefix: str

    def check(self, item: CheckRunBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CheckRunBatchRequiredJobIdRule:
    message: str

    def check(self, item: CheckRunBatch) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunBatchValidator:
    """Runs every rule of a check run batch."""

    rules: list[CheckRunBatchRule]

    def validate(self, item: CheckRunBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CheckRunBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_batch_validator() -> CheckRunBatchValidator:
    return CheckRunBatchValidator(
        rules=[CheckRunBatchJobIdLengthRule(max_length=16), CheckRunBatchCodeLengthRule(max_length=32), CheckRunBatchAllowedJobIdRule(allowed=["default"]), CheckRunBatchCodePrefixRule(prefix="Q"), CheckRunBatchRequiredJobIdRule(message="check run batch needs this field")],
    )


class CheckRunBatchStore(Protocol):
    """Keeps check run batches by code."""

    def find(self, code: str) -> CheckRunBatch | None: ...

    def save(self, item: CheckRunBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunBatch]: ...


@dataclass
class MemoryCheckRunBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunBatch]
    order: list[str]

    def find(self, code: str) -> CheckRunBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunBatch) -> None:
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

    def list(self) -> list[CheckRunBatch]:
        out: list[CheckRunBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_batch_store() -> CheckRunBatchStore:
    return MemoryCheckRunBatchStore(items={}, order=[])


@dataclass
class CachedCheckRunBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunBatchStore
    entries: dict[str, CheckRunBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunBatch]:
        return self.inner.list()


def new_cached_check_run_batch_store(inner: MemoryCheckRunBatchStore, ttl: int, clock: Clock) -> CheckRunBatchStore:
    return CachedCheckRunBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunBatchQuery:
    """Selects check run batches. Empty fields match all."""

    label: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunBatch]) -> list[CheckRunBatch]:
        matched: list[CheckRunBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_batches(store: CheckRunBatchStore, query: CheckRunBatchQuery) -> list[CheckRunBatch]:
    return query.apply(store.list())


class CheckRunBatchAdjuster(Protocol):
    """One step of the check run batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunBatch, value: float) -> float: ...


@dataclass
class LabelCheckRunBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CheckRunBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedCheckRunBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CheckRunBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CheckRunBatchPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: CheckRunBatch, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class MinimumCheckRunBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CheckRunBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCheckRunBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CheckRunBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCheckRunBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CheckRunBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CheckRunBatchEngine:
    """Runs the check run batch steps in order and keeps a trace of each."""

    steps: list[CheckRunBatchAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CheckRunBatch) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CheckRunBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_check_run_batch_engine(flags: Registry) -> CheckRunBatchEngine:
    return CheckRunBatchEngine(
        steps=[LabelCheckRunBatchAdjuster(factors={"online": 0.71, "east": 1.14, "west": 1.02}), FlaggedCheckRunBatchAdjuster(flags=flags, flag="check-run-batch-capped", percent=5.3), CheckRunBatchPriorityOffsetAdjuster(weight=0.37), MinimumCheckRunBatchAdjuster(minimum=20.7), PercentCheckRunBatchAdjuster(percent=6.7), TieredCheckRunBatchAdjuster(bounds=[1673.0, 5839.0, 8187.0], rates=[1.0, 1.15, 0.91])],
        trace=[],
        floor=3.4,
        ceiling=20531.6,
    )


def check_run_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63815.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63815.0:
            break
        spent += amount
        accepted += 1
    return accepted


def check_run_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
