"""Schedule quotas: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduleQuotaStatus(StrEnum):
    """Where a schedule quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduleQuota:
    """One schedule quota, with what the planners need to act on it."""

    code: str
    title: str
    model_id: str
    grace_days: int
    source: str
    status: ScheduleQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduleQuotaStatus) -> bool:
        match self.status:
            case ScheduleQuotaStatus.NEW:
                return next_ == ScheduleQuotaStatus.FAILED
            case ScheduleQuotaStatus.QUEUED:
                match next_:
                    case ScheduleQuotaStatus.FAILED:
                        return True
                return False
            case ScheduleQuotaStatus.RUNNING:
                match next_:
                    case ScheduleQuotaStatus.DONE | ScheduleQuotaStatus.FAILED:
                        return True
                return False
            case ScheduleQuotaStatus.DONE:
                match next_:
                    case ScheduleQuotaStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduleQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> ScheduleQuota:
        return ScheduleQuota(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            grace_days=self.grace_days,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_schedule_quota(code: str, title: str) -> ScheduleQuota:
    """Starts a schedule quota in status new."""
    return ScheduleQuota(
        code=code,
        title=title,
        model_id="",
        grace_days=0,
        source="",
        status=ScheduleQuotaStatus.NEW,
    )


class ScheduleQuotaRule(Protocol):
    """A rule a schedule quota must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleQuota) -> list[str]: ...


@dataclass
class ScheduleQuotaSourceLengthRule:
    max_length: int

    def check(self, item: ScheduleQuota) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleQuotaRequiredTitleRule:
    message: str

    def check(self, item: ScheduleQuota) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleQuotaCodeLengthRule:
    max_length: int

    def check(self, item: ScheduleQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleQuotaValidator:
    """Runs every rule of a schedule quota."""

    rules: list[ScheduleQuotaRule]

    def validate(self, item: ScheduleQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduleQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_quota_validator() -> ScheduleQuotaValidator:
    return ScheduleQuotaValidator(
        rules=[ScheduleQuotaSourceLengthRule(max_length=64), ScheduleQuotaRequiredTitleRule(message="schedule quota needs this field"), ScheduleQuotaCodeLengthRule(max_length=255)],
    )


class ScheduleQuotaStore(Protocol):
    """Keeps schedule quotas by code."""

    def find(self, code: str) -> ScheduleQuota | None: ...

    def save(self, item: ScheduleQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleQuota]: ...


@dataclass
class MemoryScheduleQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleQuota]
    order: list[str]

    def find(self, code: str) -> ScheduleQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleQuota) -> None:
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

    def list(self) -> list[ScheduleQuota]:
        out: list[ScheduleQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_quota_store() -> ScheduleQuotaStore:
    return MemoryScheduleQuotaStore(items={}, order=[])


@dataclass
class CachedScheduleQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleQuotaStore
    entries: dict[str, ScheduleQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleQuota]:
        return self.inner.list()


def new_cached_schedule_quota_store(inner: MemoryScheduleQuotaStore, ttl: int, clock: Clock) -> ScheduleQuotaStore:
    return CachedScheduleQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleQuotaQuery:
    """Selects schedule quotas. Empty fields match all."""

    source: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleQuota) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleQuota]) -> list[ScheduleQuota]:
        matched: list[ScheduleQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_quotas(store: ScheduleQuotaStore, query: ScheduleQuotaQuery) -> list[ScheduleQuota]:
    return query.apply(store.list())


class ScheduleQuotaModifier(Protocol):
    """One step of the schedule quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleQuota, value: float) -> float: ...


@dataclass
class MinimumScheduleQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduleQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapScheduleQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduleQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SourceScheduleQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: ScheduleQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredScheduleQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduleQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduleQuotaEngine:
    """Runs the schedule quota steps in order and keeps a trace of each."""

    steps: list[ScheduleQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduleQuota) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ScheduleQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_schedule_quota_engine() -> ScheduleQuotaEngine:
    return ScheduleQuotaEngine(
        steps=[MinimumScheduleQuotaAdjuster(minimum=18.8), CapScheduleQuotaAdjuster(cap=6004.0), SourceScheduleQuotaAdjuster(factors={"north": 0.98, "online": 1.06}), TieredScheduleQuotaAdjuster(bounds=[1168.0, 4329.0, 7786.0, 9251.0], rates=[1.13, 0.9, 1.08, 1.03])],
        trace=[],
        floor=1.3,
        ceiling=69845.9,
    )


@dataclass
class ScheduleQuotaCoordinator:
    """Moves schedule quotas through their life cycle and keeps a journal of what it did."""

    store: ScheduleQuotaStore
    validator: ScheduleQuotaValidator
    clock: Clock
    journal: list[str]
    engine: ScheduleQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduleQuotaStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduleQuotaStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule quota {code} not found")
        result = self.engine.evaluate(item)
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


def new_schedule_quota_coordinator(store: ScheduleQuotaStore, clock: Clock) -> ScheduleQuotaCoordinator:
    return ScheduleQuotaCoordinator(
        store=store,
        validator=default_schedule_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_schedule_quota_engine(),
    )


def merge_schedule_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_schedule_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schedule-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
