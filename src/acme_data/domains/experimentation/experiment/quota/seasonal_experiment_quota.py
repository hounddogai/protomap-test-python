"""Seasonal experiment quotas: the record, its validation rules, stores, calculation, workflow, and policies."""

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


class SeasonalExperimentQuotaStatus(StrEnum):
    """Where a seasonal experiment quota is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalExperimentQuota:
    """The record of a seasonal experiment quota and its current status."""

    code: str
    title: str
    row_count: int
    unit: str
    retries: int
    attempts: int
    revision: int
    maximum: float
    sample_rate: float
    feature_name: str
    status: SeasonalExperimentQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExperimentQuotaStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalExperimentQuotaStatus) -> bool:
        match self.status:
            case SeasonalExperimentQuotaStatus.DRAFT:
                match next_:
                    case SeasonalExperimentQuotaStatus.PENDING | SeasonalExperimentQuotaStatus.CLOSED:
                        return True
                return False
            case SeasonalExperimentQuotaStatus.PENDING:
                return next_ == SeasonalExperimentQuotaStatus.ACTIVE
            case SeasonalExperimentQuotaStatus.ACTIVE:
                return next_ == SeasonalExperimentQuotaStatus.CLOSED
            case SeasonalExperimentQuotaStatus.SUSPENDED:
                return next_ == SeasonalExperimentQuotaStatus.CLOSED
        return False

    def move_to(self, next_: SeasonalExperimentQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal experiment quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_total(self) -> float:
        return round(float(self.retries) + self.maximum, 2)

    def copy(self) -> SeasonalExperimentQuota:
        return SeasonalExperimentQuota(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            unit=self.unit,
            retries=self.retries,
            attempts=self.attempts,
            revision=self.revision,
            maximum=self.maximum,
            sample_rate=self.sample_rate,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_seasonal_experiment_quota(code: str, title: str) -> SeasonalExperimentQuota:
    """Starts a seasonal experiment quota in status draft."""
    return SeasonalExperimentQuota(
        code=code,
        title=title,
        row_count=0,
        unit="",
        retries=0,
        attempts=0,
        revision=0,
        maximum=0.0,
        sample_rate=0.0,
        feature_name="",
        status=SeasonalExperimentQuotaStatus.DRAFT,
    )


class SeasonalExperimentQuotaRule(Protocol):
    """A rule a seasonal experiment quota must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExperimentQuota) -> list[str]: ...


@dataclass
class SeasonalExperimentQuotaRetriesRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalExperimentQuota) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class SeasonalExperimentQuotaRequiredFeatureNameRule:
    message: str

    def check(self, item: SeasonalExperimentQuota) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExperimentQuotaAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalExperimentQuota) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class SeasonalExperimentQuotaRequiredCodeRule:
    message: str

    def check(self, item: SeasonalExperimentQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExperimentQuotaValidator:
    """Runs every rule of a seasonal experiment quota."""

    rules: list[SeasonalExperimentQuotaRule]

    def validate(self, item: SeasonalExperimentQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalExperimentQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExperimentQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_experiment_quota_validator() -> SeasonalExperimentQuotaValidator:
    return SeasonalExperimentQuotaValidator(
        rules=[SeasonalExperimentQuotaRetriesRangeRule(min=64, max=120), SeasonalExperimentQuotaRequiredFeatureNameRule(message="seasonal experiment quota needs an entry"), SeasonalExperimentQuotaAttemptsRangeRule(min=16, max=86400), SeasonalExperimentQuotaRequiredCodeRule(message="seasonal experiment quota needs an entry")],
    )


class SeasonalExperimentQuotaStore(Protocol):
    """Keeps seasonal experiment quotas by code."""

    def find(self, code: str) -> SeasonalExperimentQuota | None: ...

    def save(self, item: SeasonalExperimentQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalExperimentQuota]: ...


@dataclass
class MemorySeasonalExperimentQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalExperimentQuota]
    order: list[str]

    def find(self, code: str) -> SeasonalExperimentQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalExperimentQuota) -> None:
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

    def list(self) -> list[SeasonalExperimentQuota]:
        out: list[SeasonalExperimentQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_experiment_quota_store() -> SeasonalExperimentQuotaStore:
    return MemorySeasonalExperimentQuotaStore(items={}, order=[])


@dataclass
class CachedSeasonalExperimentQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalExperimentQuotaStore
    entries: dict[str, SeasonalExperimentQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalExperimentQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalExperimentQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalExperimentQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalExperimentQuota]:
        return self.inner.list()


def new_cached_seasonal_experiment_quota_store(
    inner: MemorySeasonalExperimentQuotaStore,
    ttl: int,
    clock: Clock,
) -> SeasonalExperimentQuotaStore:
    return CachedSeasonalExperimentQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalExperimentQuotaQuery:
    """Selects seasonal experiment quotas. Empty fields match all."""

    unit: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalExperimentQuota) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalExperimentQuota]) -> list[SeasonalExperimentQuota]:
        matched: list[SeasonalExperimentQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_experiment_quotas(
    store: SeasonalExperimentQuotaStore,
    query: SeasonalExperimentQuotaQuery,
) -> list[SeasonalExperimentQuota]:
    return query.apply(store.list())


class SeasonalExperimentQuotaModifier(Protocol):
    """One step of the seasonal experiment quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalExperimentQuota, value: float) -> float: ...


@dataclass
class TieredSeasonalExperimentQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalExperimentQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedSeasonalExperimentQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalExperimentQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentSeasonalExperimentQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalExperimentQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalExperimentQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalExperimentQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalExperimentQuotaEngine:
    """Runs the seasonal experiment quota steps in order and keeps a trace of each."""

    steps: list[SeasonalExperimentQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalExperimentQuota) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[SeasonalExperimentQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_experiment_quota_engine(flags: Registry) -> SeasonalExperimentQuotaEngine:
    return SeasonalExperimentQuotaEngine(
        steps=[TieredSeasonalExperimentQuotaAdjuster(bounds=[359.0, 9937.0], rates=[1.0, 0.9]), FlaggedSeasonalExperimentQuotaAdjuster(flags=flags, flag="seasonal-experiment-quota-adaptive", percent=-2.4), PercentSeasonalExperimentQuotaAdjuster(percent=8.6), RoundingSeasonalExperimentQuotaAdjuster(step=5.0)],
        trace=[],
        floor=4.4,
        ceiling=80060.1,
    )


@dataclass
class SeasonalExperimentQuotaService:
    """Moves seasonal experiment quotas through their life cycle and keeps a journal of what it did."""

    store: SeasonalExperimentQuotaStore
    validator: SeasonalExperimentQuotaValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalExperimentQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal experiment quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalExperimentQuotaStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal experiment quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalExperimentQuotaStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal experiment quota {code} not found")
        result = self.engine.price(item)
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


def new_seasonal_experiment_quota_service(
    store: SeasonalExperimentQuotaStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalExperimentQuotaService:
    return SeasonalExperimentQuotaService(
        store=store,
        validator=default_seasonal_experiment_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_experiment_quota_engine(flags),
    )


def probe_seasonal_experiment_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-experiment-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_seasonal_experiment_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_seasonal_experiment_quota(score: float) -> str:
    """Names the band a seasonal experiment quota score falls in."""
    if score < 74.9:
        return "ok"
    if score < 98.8:
        return "watch"
    return "elevated"
