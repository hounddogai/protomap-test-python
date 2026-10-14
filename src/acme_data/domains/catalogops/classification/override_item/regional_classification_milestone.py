"""Regional classification milestones: the record, its validation rules, stores, calculation, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.regional_certification_review.batched_certification_audit import (
    BatchedCertificationAudit,
)
from acme_data.domains.catalogops.certification.regional_certification_review.legacy_certification_review import (
    classify_legacy_certification_review,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RegionalClassificationMilestoneStatus(StrEnum):
    """Where a regional classification milestone is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalClassificationMilestone:
    """One regional classification milestone, with what the planners need to act on it."""

    code: str
    name: str
    pinned: bool
    currency: str
    phone: str
    accuracy: float
    active: bool
    column: str
    status: RegionalClassificationMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalClassificationMilestoneStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalClassificationMilestoneStatus) -> bool:
        match self.status:
            case RegionalClassificationMilestoneStatus.IDLE:
                return next_ == RegionalClassificationMilestoneStatus.READY
            case RegionalClassificationMilestoneStatus.WARMING:
                return next_ == RegionalClassificationMilestoneStatus.STOPPED
            case RegionalClassificationMilestoneStatus.READY:
                return next_ == RegionalClassificationMilestoneStatus.DRAINING or next_ == RegionalClassificationMilestoneStatus.STOPPED
            case RegionalClassificationMilestoneStatus.DRAINING:
                return next_ == RegionalClassificationMilestoneStatus.STOPPED
        return False

    def move_to(self, next_: RegionalClassificationMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional classification milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return self.accuracy

    def copy(self) -> RegionalClassificationMilestone:
        return RegionalClassificationMilestone(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            currency=self.currency,
            phone=self.phone,
            accuracy=self.accuracy,
            active=self.active,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_classification_milestone(code: str, name: str) -> RegionalClassificationMilestone:
    """Starts a regional classification milestone in status idle."""
    return RegionalClassificationMilestone(
        code=code,
        name=name,
        pinned=False,
        currency="",
        phone="",
        accuracy=0.0,
        active=False,
        column="",
        status=RegionalClassificationMilestoneStatus.IDLE,
    )


class RegionalClassificationMilestoneRule(Protocol):
    """A rule a regional classification milestone must pass. Check returns its problems, or none."""

    def check(self, item: RegionalClassificationMilestone) -> list[str]: ...


@dataclass
class RegionalClassificationMilestonePinnedGuardRule:
    limit: float

    def check(self, item: RegionalClassificationMilestone) -> list[str]:
        if item.pinned and item.accuracy > self.limit:
            return [f"accuracy {item.accuracy} exceeds {self.limit} while pinned"]
        return []


@dataclass
class RegionalClassificationMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: RegionalClassificationMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalClassificationMilestonePhoneLengthRule:
    max_length: int

    def check(self, item: RegionalClassificationMilestone) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalClassificationMilestoneAllowedNameRule:
    allowed: list[str]

    def check(self, item: RegionalClassificationMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class RegionalClassificationMilestoneRequiredCodeRule:
    message: str

    def check(self, item: RegionalClassificationMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalClassificationMilestoneValidator:
    """Runs every rule of a regional classification milestone."""

    rules: list[RegionalClassificationMilestoneRule]

    def validate(self, item: RegionalClassificationMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalClassificationMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalClassificationMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_classification_milestone_validator() -> RegionalClassificationMilestoneValidator:
    return RegionalClassificationMilestoneValidator(
        rules=[RegionalClassificationMilestonePinnedGuardRule(limit=7.0), RegionalClassificationMilestoneCodePrefixRule(prefix="Q"), RegionalClassificationMilestonePhoneLengthRule(max_length=255), RegionalClassificationMilestoneAllowedNameRule(allowed=["manual", "adaptive"]), RegionalClassificationMilestoneRequiredCodeRule(message="regional classification milestone needs this field")],
    )


class RegionalClassificationMilestoneStore(Protocol):
    """Keeps regional classification milestones by code."""

    def find(self, code: str) -> RegionalClassificationMilestone | None: ...

    def save(self, item: RegionalClassificationMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalClassificationMilestone]: ...


@dataclass
class MemoryRegionalClassificationMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalClassificationMilestone]
    order: list[str]

    def find(self, code: str) -> RegionalClassificationMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalClassificationMilestone) -> None:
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

    def list(self) -> list[RegionalClassificationMilestone]:
        out: list[RegionalClassificationMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_classification_milestone_store() -> RegionalClassificationMilestoneStore:
    return MemoryRegionalClassificationMilestoneStore(items={}, order=[])


@dataclass
class CachedRegionalClassificationMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalClassificationMilestoneStore
    entries: dict[str, RegionalClassificationMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalClassificationMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalClassificationMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalClassificationMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalClassificationMilestone]:
        return self.inner.list()


def new_cached_regional_classification_milestone_store(
    inner: MemoryRegionalClassificationMilestoneStore,
    ttl: int,
    clock: Clock,
) -> RegionalClassificationMilestoneStore:
    return CachedRegionalClassificationMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalClassificationMilestoneQuery:
    """Selects regional classification milestones. Empty fields match all."""

    name: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalClassificationMilestone) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalClassificationMilestone]) -> list[RegionalClassificationMilestone]:
        matched: list[RegionalClassificationMilestone] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_classification_milestones(
    store: RegionalClassificationMilestoneStore,
    query: RegionalClassificationMilestoneQuery,
) -> list[RegionalClassificationMilestone]:
    return query.apply(store.list())


class RegionalClassificationMilestoneModifier(Protocol):
    """One step of the regional classification milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalClassificationMilestone, value: float) -> float: ...


@dataclass
class TieredRegionalClassificationMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalClassificationMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRegionalClassificationMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalClassificationMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRegionalClassificationMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalClassificationMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalClassificationMilestoneEngine:
    """Runs the regional classification milestone steps in order and keeps a trace of each."""

    steps: list[RegionalClassificationMilestoneModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalClassificationMilestone) -> float:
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

    def evaluate_all(self, items: list[RegionalClassificationMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_classification_milestone_engine() -> RegionalClassificationMilestoneEngine:
    return RegionalClassificationMilestoneEngine(
        steps=[TieredRegionalClassificationMilestoneAdjuster(bounds=[4802.0, 5512.0, 7021.0, 8052.0], rates=[1.02, 0.99, 1.16, 0.8]), MinimumRegionalClassificationMilestoneAdjuster(minimum=39.8), CapRegionalClassificationMilestoneAdjuster(cap=48358.0)],
        trace=[],
        floor=1.1,
        ceiling=41649.0,
    )


@dataclass
class RegionalClassificationMilestoneDesk:
    """Moves regional classification milestones through their life cycle and keeps a journal of what it did."""

    store: RegionalClassificationMilestoneStore
    validator: RegionalClassificationMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: RegionalClassificationMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional classification milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalClassificationMilestoneStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional classification milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalClassificationMilestoneStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional classification milestone {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_regional_classification_milestone_desk(
    store: RegionalClassificationMilestoneStore,
    clock: Clock,
) -> RegionalClassificationMilestoneDesk:
    return RegionalClassificationMilestoneDesk(
        store=store,
        validator=default_regional_classification_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_classification_milestone_engine(),
    )


def regional_classification_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9801.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9801.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_classification_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def regional_classification_milestone_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_batched_certification_audits_for_milestone(
    items: list[BatchedCertificationAudit],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_regional_classification_milestones_from_audit(
    items: list[BatchedCertificationAudit],
) -> list[RegionalClassificationMilestone]:
    out: list[RegionalClassificationMilestone] = []
    for item in items:
        derived = new_regional_classification_milestone(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def classify_regional_classification_milestone(item: RegionalClassificationMilestone) -> str:
    return classify_legacy_certification_review(item.measured_value())
