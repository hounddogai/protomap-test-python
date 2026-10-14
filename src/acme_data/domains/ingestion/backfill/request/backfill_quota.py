"""Backfill quotas: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BackfillQuotaStatus(StrEnum):
    """Where a backfill quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BackfillQuota:
    """The record of a backfill quota and its current status."""

    code: str
    label: str
    rate: float
    drift: float
    country: str
    status: BackfillQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BackfillQuotaStatus) -> bool:
        match self.status:
            case BackfillQuotaStatus.NEW:
                match next_:
                    case BackfillQuotaStatus.RUNNING | BackfillQuotaStatus.FAILED:
                        return True
                return False
            case BackfillQuotaStatus.QUEUED:
                return next_ == BackfillQuotaStatus.FAILED
            case BackfillQuotaStatus.RUNNING:
                match next_:
                    case BackfillQuotaStatus.DONE:
                        return True
                return False
            case BackfillQuotaStatus.DONE:
                return next_ == BackfillQuotaStatus.FAILED
        return False

    def move_to(self, next_: BackfillQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_value(self) -> float:
        return round(self.drift - self.rate, 2)

    def copy(self) -> BackfillQuota:
        return BackfillQuota(
            code=self.code,
            label=self.label,
            rate=self.rate,
            drift=self.drift,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_backfill_quota(code: str, label: str) -> BackfillQuota:
    """Starts a backfill quota in status new."""
    return BackfillQuota(code=code, label=label, rate=0.0, drift=0.0, country="", status=BackfillQuotaStatus.NEW)


class BackfillQuotaRule(Protocol):
    """A rule a backfill quota must pass. Check returns its problems, or none."""

    def check(self, item: BackfillQuota) -> list[str]: ...


@dataclass
class BackfillQuotaCountryLengthRule:
    max_length: int

    def check(self, item: BackfillQuota) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillQuotaRateRangeRule:
    min: float
    max: float

    def check(self, item: BackfillQuota) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class BackfillQuotaRequiredCodeRule:
    message: str

    def check(self, item: BackfillQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillQuotaValidator:
    """Runs every rule of a backfill quota."""

    rules: list[BackfillQuotaRule]

    def validate(self, item: BackfillQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BackfillQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_quota_validator() -> BackfillQuotaValidator:
    return BackfillQuotaValidator(
        rules=[BackfillQuotaCountryLengthRule(max_length=64), BackfillQuotaRateRangeRule(min=5.0, max=2686.4), BackfillQuotaRequiredCodeRule(message="backfill quota needs a value")],
    )


class BackfillQuotaStore(Protocol):
    """Keeps backfill quotas by code."""

    def find(self, code: str) -> BackfillQuota | None: ...

    def save(self, item: BackfillQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillQuota]: ...


@dataclass
class MemoryBackfillQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillQuota]
    order: list[str]

    def find(self, code: str) -> BackfillQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillQuota) -> None:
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

    def list(self) -> list[BackfillQuota]:
        out: list[BackfillQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_quota_store() -> BackfillQuotaStore:
    return MemoryBackfillQuotaStore(items={}, order=[])


@dataclass
class CachedBackfillQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillQuotaStore
    entries: dict[str, BackfillQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillQuota]:
        return self.inner.list()


def new_cached_backfill_quota_store(inner: MemoryBackfillQuotaStore, ttl: int, clock: Clock) -> BackfillQuotaStore:
    return CachedBackfillQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillQuotaQuery:
    """Selects backfill quotas. Empty fields match all."""

    country: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillQuota) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillQuota]) -> list[BackfillQuota]:
        matched: list[BackfillQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_quotas(store: BackfillQuotaStore, query: BackfillQuotaQuery) -> list[BackfillQuota]:
    return query.apply(store.list())


class BackfillQuotaStep(Protocol):
    """One step of the backfill quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillQuota, value: float) -> float: ...


@dataclass
class PercentBackfillQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BackfillQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedBackfillQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BackfillQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBackfillQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BackfillQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredBackfillQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BackfillQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapBackfillQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BackfillQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumBackfillQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BackfillQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BackfillQuotaEngine:
    """Runs the backfill quota steps in order and keeps a trace of each."""

    steps: list[BackfillQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BackfillQuota) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[BackfillQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_backfill_quota_engine(flags: Registry) -> BackfillQuotaEngine:
    return BackfillQuotaEngine(
        steps=[PercentBackfillQuotaAdjuster(percent=9.3), FlaggedBackfillQuotaAdjuster(flags=flags, flag="backfill-quota-weighted", percent=6.9), RoundingBackfillQuotaAdjuster(step=0.1), TieredBackfillQuotaAdjuster(bounds=[6406.0, 6660.0], rates=[1.06, 0.84]), CapBackfillQuotaAdjuster(cap=30386.0), MinimumBackfillQuotaAdjuster(minimum=30.4)],
        trace=[],
        floor=0.8,
        ceiling=42390.2,
    )


@dataclass
class BackfillQuotaView:
    """How screens and exports show a backfill quota."""

    code: str
    label: str
    rate: str
    drift: str
    country: str
    status_label: str


def to_backfill_quota_view(item: BackfillQuota) -> BackfillQuotaView:
    return BackfillQuotaView(
        code=item.code,
        label=item.label,
        rate=format(item.rate, ".2f"),
        drift=format(item.drift, ".2f"),
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_backfill_quota_views(items: list[BackfillQuota]) -> list[BackfillQuotaView]:
    views: list[BackfillQuotaView] = []
    for item in items:
        views.append(to_backfill_quota_view(item))
    return views


def sum_backfill_quota_view(view: BackfillQuotaView) -> float:
    parsed_rate = float(view.rate)
    parsed_drift = float(view.drift)
    return parsed_rate + parsed_drift


@dataclass
class BackfillQuotaDesk:
    """Moves backfill quotas through their life cycle and keeps a journal of what it did."""

    store: BackfillQuotaStore
    validator: BackfillQuotaValidator
    clock: Clock
    journal: list[str]
    engine: BackfillQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(BackfillQuotaStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BackfillQuotaStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill quota {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_backfill_quota_desk(store: BackfillQuotaStore, clock: Clock, flags: Registry) -> BackfillQuotaDesk:
    return BackfillQuotaDesk(
        store=store,
        validator=default_backfill_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_backfill_quota_engine(flags),
    )


def probe_backfill_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("backfill-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_backfill_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
