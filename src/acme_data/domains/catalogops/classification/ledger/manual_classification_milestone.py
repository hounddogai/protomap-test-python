"""Manual classification milestones: the record, its validation rules, stores, calculation, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.domain_segment.rolling_domain_adjustment import (
    RollingDomainAdjustment,
    normalize_rolling_domain_adjustment_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ManualClassificationMilestoneStatus(StrEnum):
    """Where a manual classification milestone is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualClassificationMilestone:
    """One manual classification milestone, with what the planners need to act on it."""

    code: str
    title: str
    duration_minutes: int
    version: int
    phone: str
    country: str
    status: ManualClassificationMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualClassificationMilestoneStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualClassificationMilestoneStatus) -> bool:
        match self.status:
            case ManualClassificationMilestoneStatus.REQUESTED:
                match next_:
                    case ManualClassificationMilestoneStatus.GRANTED:
                        return True
                return False
            case ManualClassificationMilestoneStatus.GRANTED:
                match next_:
                    case ManualClassificationMilestoneStatus.REVOKED | ManualClassificationMilestoneStatus.EXPIRED:
                        return True
                return False
            case ManualClassificationMilestoneStatus.REVOKED:
                return next_ == ManualClassificationMilestoneStatus.EXPIRED
        return False

    def move_to(self, next_: ManualClassificationMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual classification milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'manual classification milestone'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.version) + float(self.duration_minutes), 2)

    def copy(self) -> ManualClassificationMilestone:
        return ManualClassificationMilestone(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            version=self.version,
            phone=self.phone,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_manual_classification_milestone(code: str, title: str) -> ManualClassificationMilestone:
    """Starts a manual classification milestone in status requested."""
    return ManualClassificationMilestone(
        code=code,
        title=title,
        duration_minutes=0,
        version=0,
        phone="",
        country="",
        status=ManualClassificationMilestoneStatus.REQUESTED,
    )


class ManualClassificationMilestoneRule(Protocol):
    """A rule a manual classification milestone must pass. Check returns its problems, or none."""

    def check(self, item: ManualClassificationMilestone) -> list[str]: ...


@dataclass
class ManualClassificationMilestoneRequiredTitleRule:
    message: str

    def check(self, item: ManualClassificationMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualClassificationMilestonePhoneLengthRule:
    max_length: int

    def check(self, item: ManualClassificationMilestone) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualClassificationMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: ManualClassificationMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualClassificationMilestoneRequiredCountryRule:
    message: str

    def check(self, item: ManualClassificationMilestone) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualClassificationMilestoneVersionRangeRule:
    min: int
    max: int

    def check(self, item: ManualClassificationMilestone) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualClassificationMilestoneValidator:
    """Runs every rule of a manual classification milestone."""

    rules: list[ManualClassificationMilestoneRule]

    def validate(self, item: ManualClassificationMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualClassificationMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualClassificationMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_classification_milestone_validator() -> ManualClassificationMilestoneValidator:
    return ManualClassificationMilestoneValidator(
        rules=[ManualClassificationMilestoneRequiredTitleRule(message="manual classification milestone needs an entry"), ManualClassificationMilestonePhoneLengthRule(max_length=80), ManualClassificationMilestoneTitleLengthRule(max_length=32), ManualClassificationMilestoneRequiredCountryRule(message="manual classification milestone needs an entry"), ManualClassificationMilestoneVersionRangeRule(min=80, max=3600)],
    )


class ManualClassificationMilestoneStore(Protocol):
    """Keeps manual classification milestones by code."""

    def find(self, code: str) -> ManualClassificationMilestone | None: ...

    def save(self, item: ManualClassificationMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualClassificationMilestone]: ...


@dataclass
class MemoryManualClassificationMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualClassificationMilestone]
    order: list[str]

    def find(self, code: str) -> ManualClassificationMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualClassificationMilestone) -> None:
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

    def list(self) -> list[ManualClassificationMilestone]:
        out: list[ManualClassificationMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_classification_milestone_store() -> ManualClassificationMilestoneStore:
    return MemoryManualClassificationMilestoneStore(items={}, order=[])


@dataclass
class CachedManualClassificationMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualClassificationMilestoneStore
    entries: dict[str, ManualClassificationMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualClassificationMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualClassificationMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualClassificationMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualClassificationMilestone]:
        return self.inner.list()


def new_cached_manual_classification_milestone_store(
    inner: MemoryManualClassificationMilestoneStore,
    ttl: int,
    clock: Clock,
) -> ManualClassificationMilestoneStore:
    return CachedManualClassificationMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualClassificationMilestoneQuery:
    """Selects manual classification milestones. Empty fields match all."""

    country: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualClassificationMilestone) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualClassificationMilestone]) -> list[ManualClassificationMilestone]:
        matched: list[ManualClassificationMilestone] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_classification_milestones(
    store: ManualClassificationMilestoneStore,
    query: ManualClassificationMilestoneQuery,
) -> list[ManualClassificationMilestone]:
    return query.apply(store.list())


class ManualClassificationMilestoneModifier(Protocol):
    """One step of the manual classification milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualClassificationMilestone, value: float) -> float: ...


@dataclass
class CountryManualClassificationMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ManualClassificationMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredManualClassificationMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualClassificationMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapManualClassificationMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualClassificationMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualClassificationMilestoneEngine:
    """Runs the manual classification milestone steps in order and keeps a trace of each."""

    steps: list[ManualClassificationMilestoneModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualClassificationMilestone) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[ManualClassificationMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_classification_milestone_engine() -> ManualClassificationMilestoneEngine:
    return ManualClassificationMilestoneEngine(
        steps=[CountryManualClassificationMilestoneAdjuster(factors={"online": 1.0, "south": 1.19, "retail": 1.28}), TieredManualClassificationMilestoneAdjuster(bounds=[852.0, 2779.0, 3921.0, 4839.0], rates=[0.88, 1.07, 1.03, 0.91]), CapManualClassificationMilestoneAdjuster(cap=28160.0)],
        trace=[],
        floor=3.1,
        ceiling=34380.6,
    )


@dataclass
class ManualClassificationMilestoneCoordinator:
    """Moves manual classification milestones through their life cycle and keeps a journal of what it did."""

    store: ManualClassificationMilestoneStore
    validator: ManualClassificationMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: ManualClassificationMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual classification milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualClassificationMilestoneStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual classification milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualClassificationMilestoneStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual classification milestone {code} not found")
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


def new_manual_classification_milestone_coordinator(
    store: ManualClassificationMilestoneStore,
    clock: Clock,
) -> ManualClassificationMilestoneCoordinator:
    return ManualClassificationMilestoneCoordinator(
        store=store,
        validator=default_manual_classification_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_classification_milestone_engine(),
    )


def manual_classification_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_classification_milestone_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_rolling_domain_adjustments_for_milestone(items: list[RollingDomainAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_manual_classification_milestones_from_adjustment(
    items: list[RollingDomainAdjustment],
) -> list[ManualClassificationMilestone]:
    out: list[ManualClassificationMilestone] = []
    for item in items:
        derived = new_manual_classification_milestone(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_manual_classification_milestone(item: ManualClassificationMilestone) -> str:
    return normalize_rolling_domain_adjustment_code(item.code)
