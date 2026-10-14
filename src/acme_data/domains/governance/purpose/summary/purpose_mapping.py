"""Purpose mappings: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.review.audit_checkpoint import audit_checkpoint_weight
from acme_data.domains.governance.audit.review.audit_review import AuditReview
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PurposeMappingStatus(StrEnum):
    """Where a purpose mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PurposeMapping:
    """One purpose mapping, with what the planners need to act on it."""

    code: str
    name: str
    unit: str
    limit: int
    duration_minutes: int
    phone: str
    minimum: float
    null_ratio: float
    notes: str
    status: PurposeMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PurposeMappingStatus) -> bool:
        match self.status:
            case PurposeMappingStatus.PROPOSED:
                match next_:
                    case PurposeMappingStatus.REJECTED | PurposeMappingStatus.WITHDRAWN:
                        return True
                return False
            case PurposeMappingStatus.APPROVED:
                return next_ == PurposeMappingStatus.REJECTED or next_ == PurposeMappingStatus.WITHDRAWN
            case PurposeMappingStatus.REJECTED:
                match next_:
                    case PurposeMappingStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_value(self) -> float:
        return round(self.null_ratio - float(self.duration_minutes), 2)

    def copy(self) -> PurposeMapping:
        return PurposeMapping(
            code=self.code,
            name=self.name,
            unit=self.unit,
            limit=self.limit,
            duration_minutes=self.duration_minutes,
            phone=self.phone,
            minimum=self.minimum,
            null_ratio=self.null_ratio,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_purpose_mapping(code: str, name: str) -> PurposeMapping:
    """Starts a purpose mapping in status proposed."""
    return PurposeMapping(
        code=code,
        name=name,
        unit="",
        limit=0,
        duration_minutes=0,
        phone="",
        minimum=0.0,
        null_ratio=0.0,
        notes="",
        status=PurposeMappingStatus.PROPOSED,
    )


class PurposeMappingRule(Protocol):
    """A rule a purpose mapping must pass. Check returns its problems, or none."""

    def check(self, item: PurposeMapping) -> list[str]: ...


@dataclass
class PurposeMappingRequiredUnitRule:
    message: str

    def check(self, item: PurposeMapping) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeMappingRequiredNameRule:
    message: str

    def check(self, item: PurposeMapping) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeMappingMinimumRangeRule:
    min: float
    max: float

    def check(self, item: PurposeMapping) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class PurposeMappingRequiredPhoneRule:
    message: str

    def check(self, item: PurposeMapping) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeMappingValidator:
    """Runs every rule of a purpose mapping."""

    rules: list[PurposeMappingRule]

    def validate(self, item: PurposeMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PurposeMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_mapping_validator() -> PurposeMappingValidator:
    return PurposeMappingValidator(
        rules=[PurposeMappingRequiredUnitRule(message="purpose mapping needs this field"), PurposeMappingRequiredNameRule(message="purpose mapping needs an entry"), PurposeMappingMinimumRangeRule(min=0.7, max=4921.9), PurposeMappingRequiredPhoneRule(message="purpose mapping needs an entry")],
    )


class PurposeMappingStore(Protocol):
    """Keeps purpose mappings by code."""

    def find(self, code: str) -> PurposeMapping | None: ...

    def save(self, item: PurposeMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeMapping]: ...


@dataclass
class MemoryPurposeMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeMapping]
    order: list[str]

    def find(self, code: str) -> PurposeMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeMapping) -> None:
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

    def list(self) -> list[PurposeMapping]:
        out: list[PurposeMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_mapping_store() -> PurposeMappingStore:
    return MemoryPurposeMappingStore(items={}, order=[])


@dataclass
class CachedPurposeMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeMappingStore
    entries: dict[str, PurposeMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeMapping]:
        return self.inner.list()


def new_cached_purpose_mapping_store(
    inner: MemoryPurposeMappingStore,
    ttl: int,
    clock: Clock,
) -> PurposeMappingStore:
    return CachedPurposeMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeMappingQuery:
    """Selects purpose mappings. Empty fields match all."""

    unit: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeMapping) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeMapping]) -> list[PurposeMapping]:
        matched: list[PurposeMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_mappings(store: PurposeMappingStore, query: PurposeMappingQuery) -> list[PurposeMapping]:
    return query.apply(store.list())


class PurposeMappingModifier(Protocol):
    """One step of the purpose mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeMapping, value: float) -> float: ...


@dataclass
class TieredPurposeMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PurposeMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedPurposeMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PurposeMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPurposeMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PurposeMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingPurposeMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PurposeMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PurposeMappingEngine:
    """Runs the purpose mapping steps in order and keeps a trace of each."""

    steps: list[PurposeMappingModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PurposeMapping) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[PurposeMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_purpose_mapping_engine(flags: Registry) -> PurposeMappingEngine:
    return PurposeMappingEngine(
        steps=[TieredPurposeMappingAdjuster(bounds=[884.0, 5387.0, 6818.0], rates=[1.0, 0.83, 1.06]), FlaggedPurposeMappingAdjuster(flags=flags, flag="purpose-mapping-primary", percent=-5.4), MinimumPurposeMappingAdjuster(minimum=28.4), RoundingPurposeMappingAdjuster(step=0.5)],
        trace=[],
        floor=1.1,
        ceiling=55980.4,
    )


@dataclass
class PurposeMappingManager:
    """Moves purpose mappings through their life cycle and keeps a journal of what it did."""

    store: PurposeMappingStore
    validator: PurposeMappingValidator
    clock: Clock
    journal: list[str]
    engine: PurposeMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(PurposeMappingStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PurposeMappingStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose mapping {code} not found")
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


def new_purpose_mapping_manager(store: PurposeMappingStore, clock: Clock, flags: Registry) -> PurposeMappingManager:
    return PurposeMappingManager(
        store=store,
        validator=default_purpose_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_purpose_mapping_engine(flags),
    )


def normalize_purpose_mapping_code(code: str) -> str:
    """Puts a purpose mapping code in its canonical PM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PM-"):
        return clean
    return f"PM-{clean.replace(' ', '-')}"


def merge_purpose_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def purpose_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_audit_reviews_for_mapping(items: list[AuditReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_purpose_mappings_from_review(items: list[AuditReview]) -> list[PurposeMapping]:
    out: list[PurposeMapping] = []
    for item in items:
        derived = new_purpose_mapping(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def summarize_purpose_mapping(item: PurposeMapping) -> float:
    return audit_checkpoint_weight(1, True)
