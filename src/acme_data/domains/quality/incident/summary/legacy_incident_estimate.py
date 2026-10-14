"""Legacy incident estimates: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.schedule.check_run_override import CheckRunOverride
from acme_data.domains.quality.check_run.schedule.check_run_schedule import check_run_schedule_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class LegacyIncidentEstimateStatus(StrEnum):
    """Where a legacy incident estimate is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyIncidentEstimate:
    """A legacy incident estimate. Its code is unique within a tenant."""

    code: str
    name: str
    dataset_id: str
    sample_rate: float
    grace_days: int
    currency: str
    priority: int
    source: str
    status: LegacyIncidentEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyIncidentEstimateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyIncidentEstimateStatus) -> bool:
        match self.status:
            case LegacyIncidentEstimateStatus.PLANNED:
                match next_:
                    case LegacyIncidentEstimateStatus.SCHEDULED | LegacyIncidentEstimateStatus.IN_PROGRESS:
                        return True
                return False
            case LegacyIncidentEstimateStatus.SCHEDULED:
                match next_:
                    case LegacyIncidentEstimateStatus.COMPLETED:
                        return True
                return False
            case LegacyIncidentEstimateStatus.IN_PROGRESS:
                return next_ == LegacyIncidentEstimateStatus.COMPLETED or next_ == LegacyIncidentEstimateStatus.CANCELLED
            case LegacyIncidentEstimateStatus.COMPLETED:
                match next_:
                    case LegacyIncidentEstimateStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyIncidentEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy incident estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_exposure(self) -> float:
        return round(float(self.grace_days) * float(self.priority), 2)

    def copy(self) -> LegacyIncidentEstimate:
        return LegacyIncidentEstimate(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            sample_rate=self.sample_rate,
            grace_days=self.grace_days,
            currency=self.currency,
            priority=self.priority,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_legacy_incident_estimate(code: str, name: str) -> LegacyIncidentEstimate:
    """Starts a legacy incident estimate in status planned."""
    return LegacyIncidentEstimate(
        code=code,
        name=name,
        dataset_id="",
        sample_rate=0.0,
        grace_days=0,
        currency="",
        priority=0,
        source="",
        status=LegacyIncidentEstimateStatus.PLANNED,
    )


class LegacyIncidentEstimateRule(Protocol):
    """A rule a legacy incident estimate must pass. Check returns its problems, or none."""

    def check(self, item: LegacyIncidentEstimate) -> list[str]: ...


@dataclass
class LegacyIncidentEstimateCodeLengthRule:
    max_length: int

    def check(self, item: LegacyIncidentEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyIncidentEstimateNameLengthRule:
    max_length: int

    def check(self, item: LegacyIncidentEstimate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyIncidentEstimateAllowedSourceRule:
    allowed: list[str]

    def check(self, item: LegacyIncidentEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is out of range"]
        return []


@dataclass
class LegacyIncidentEstimateRequiredCodeRule:
    message: str

    def check(self, item: LegacyIncidentEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyIncidentEstimateSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: LegacyIncidentEstimate) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyIncidentEstimateCurrencyLengthRule:
    max_length: int

    def check(self, item: LegacyIncidentEstimate) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyIncidentEstimateValidator:
    """Runs every rule of a legacy incident estimate."""

    rules: list[LegacyIncidentEstimateRule]

    def validate(self, item: LegacyIncidentEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyIncidentEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyIncidentEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_incident_estimate_validator() -> LegacyIncidentEstimateValidator:
    return LegacyIncidentEstimateValidator(
        rules=[LegacyIncidentEstimateCodeLengthRule(max_length=120), LegacyIncidentEstimateNameLengthRule(max_length=64), LegacyIncidentEstimateAllowedSourceRule(allowed=["primary", "scheduled"]), LegacyIncidentEstimateRequiredCodeRule(message="legacy incident estimate needs an entry"), LegacyIncidentEstimateSampleRateRangeRule(min=6.5, max=2448.2), LegacyIncidentEstimateCurrencyLengthRule(max_length=80)],
    )


class LegacyIncidentEstimateStore(Protocol):
    """Keeps legacy incident estimates by code."""

    def find(self, code: str) -> LegacyIncidentEstimate | None: ...

    def save(self, item: LegacyIncidentEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyIncidentEstimate]: ...


@dataclass
class MemoryLegacyIncidentEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyIncidentEstimate]
    order: list[str]

    def find(self, code: str) -> LegacyIncidentEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyIncidentEstimate) -> None:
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

    def list(self) -> list[LegacyIncidentEstimate]:
        out: list[LegacyIncidentEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_incident_estimate_store() -> LegacyIncidentEstimateStore:
    return MemoryLegacyIncidentEstimateStore(items={}, order=[])


@dataclass
class CachedLegacyIncidentEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyIncidentEstimateStore
    entries: dict[str, LegacyIncidentEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyIncidentEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyIncidentEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyIncidentEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyIncidentEstimate]:
        return self.inner.list()


def new_cached_legacy_incident_estimate_store(
    inner: MemoryLegacyIncidentEstimateStore,
    ttl: int,
    clock: Clock,
) -> LegacyIncidentEstimateStore:
    return CachedLegacyIncidentEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyIncidentEstimateQuery:
    """Selects legacy incident estimates. Empty fields match all."""

    source: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyIncidentEstimate) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyIncidentEstimate]) -> list[LegacyIncidentEstimate]:
        matched: list[LegacyIncidentEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_incident_estimates(
    store: LegacyIncidentEstimateStore,
    query: LegacyIncidentEstimateQuery,
) -> list[LegacyIncidentEstimate]:
    return query.apply(store.list())


@dataclass
class LegacyIncidentEstimateDesk:
    """Moves legacy incident estimates through their life cycle and keeps a journal of what it did."""

    store: LegacyIncidentEstimateStore
    validator: LegacyIncidentEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy incident estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyIncidentEstimateStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy incident estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyIncidentEstimateStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_legacy_incident_estimate_desk(
    store: LegacyIncidentEstimateStore,
    clock: Clock,
) -> LegacyIncidentEstimateDesk:
    return LegacyIncidentEstimateDesk(
        store=store,
        validator=default_legacy_incident_estimate_validator(),
        clock=clock,
        journal=[],
    )


def legacy_incident_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50188.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50188.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_legacy_incident_estimate(score: float) -> str:
    """Names the band a legacy incident estimate score falls in."""
    if score < 30.9:
        return "minimal"
    if score < 81.4:
        return "high"
    return "critical"


def summarize_check_run_overrides_for_estimate(items: list[CheckRunOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_legacy_incident_estimates_from_override(items: list[CheckRunOverride]) -> list[LegacyIncidentEstimate]:
    out: list[LegacyIncidentEstimate] = []
    for item in items:
        derived = new_legacy_incident_estimate(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_legacy_incident_estimate(item: LegacyIncidentEstimate) -> float:
    return check_run_schedule_weight(1, True)
