"""Regional tag policy reservations: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.manifests.glossary_term_manifest import (
    glossary_term_manifest_weight,
)
from acme_data.domains.catalogops.glossary_term.manifests.scheduled_glossary_term_override import (
    ScheduledGlossaryTermOverride,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RegionalTagPolicyReservationStatus(StrEnum):
    """Where a regional tag policy reservation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalTagPolicyReservation:
    """The record of a regional tag policy reservation and its current status."""

    code: str
    name: str
    floor_value: float
    tags: list[str]
    archived: bool
    expires_at: int
    unit: str
    discount: float
    status: RegionalTagPolicyReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalTagPolicyReservationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalTagPolicyReservationStatus) -> bool:
        match self.status:
            case RegionalTagPolicyReservationStatus.NEW:
                match next_:
                    case RegionalTagPolicyReservationStatus.FAILED:
                        return True
                return False
            case RegionalTagPolicyReservationStatus.QUEUED:
                match next_:
                    case RegionalTagPolicyReservationStatus.RUNNING | RegionalTagPolicyReservationStatus.DONE:
                        return True
                return False
            case RegionalTagPolicyReservationStatus.RUNNING:
                match next_:
                    case RegionalTagPolicyReservationStatus.DONE | RegionalTagPolicyReservationStatus.FAILED:
                        return True
                return False
            case RegionalTagPolicyReservationStatus.DONE:
                return next_ == RegionalTagPolicyReservationStatus.FAILED
        return False

    def move_to(self, next_: RegionalTagPolicyReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional tag policy reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(self.floor_value - self.discount, 2)

    def copy(self) -> RegionalTagPolicyReservation:
        return RegionalTagPolicyReservation(
            code=self.code,
            name=self.name,
            floor_value=self.floor_value,
            tags=self.tags,
            archived=self.archived,
            expires_at=self.expires_at,
            unit=self.unit,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_regional_tag_policy_reservation(code: str, name: str) -> RegionalTagPolicyReservation:
    """Starts a regional tag policy reservation in status new."""
    return RegionalTagPolicyReservation(
        code=code,
        name=name,
        floor_value=0.0,
        tags=[],
        archived=False,
        expires_at=0,
        unit="",
        discount=0.0,
        status=RegionalTagPolicyReservationStatus.NEW,
    )


class RegionalTagPolicyReservationRule(Protocol):
    """A rule a regional tag policy reservation must pass. Check returns its problems, or none."""

    def check(self, item: RegionalTagPolicyReservation) -> list[str]: ...


@dataclass
class RegionalTagPolicyReservationArchivedGuardRule:
    limit: float

    def check(self, item: RegionalTagPolicyReservation) -> list[str]:
        if item.archived and item.floor_value > self.limit:
            return [f"floor value {item.floor_value} exceeds {self.limit} while archived"]
        return []


@dataclass
class RegionalTagPolicyReservationTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: RegionalTagPolicyReservation) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class RegionalTagPolicyReservationAllowedNameRule:
    allowed: list[str]

    def check(self, item: RegionalTagPolicyReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class RegionalTagPolicyReservationRequiredUnitRule:
    message: str

    def check(self, item: RegionalTagPolicyReservation) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalTagPolicyReservationRequiredCodeRule:
    message: str

    def check(self, item: RegionalTagPolicyReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalTagPolicyReservationValidator:
    """Runs every rule of a regional tag policy reservation."""

    rules: list[RegionalTagPolicyReservationRule]

    def validate(self, item: RegionalTagPolicyReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalTagPolicyReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalTagPolicyReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_tag_policy_reservation_validator() -> RegionalTagPolicyReservationValidator:
    return RegionalTagPolicyReservationValidator(
        rules=[RegionalTagPolicyReservationArchivedGuardRule(limit=5.8), RegionalTagPolicyReservationTagsLimitRule(max_count=86400, banned=["capped", "scheduled"]), RegionalTagPolicyReservationAllowedNameRule(allowed=["strict", "lenient", "primary"]), RegionalTagPolicyReservationRequiredUnitRule(message="regional tag policy reservation needs a value"), RegionalTagPolicyReservationRequiredCodeRule(message="regional tag policy reservation needs an entry")],
    )


class RegionalTagPolicyReservationStore(Protocol):
    """Keeps regional tag policy reservations by code."""

    def find(self, code: str) -> RegionalTagPolicyReservation | None: ...

    def save(self, item: RegionalTagPolicyReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalTagPolicyReservation]: ...


@dataclass
class MemoryRegionalTagPolicyReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalTagPolicyReservation]
    order: list[str]

    def find(self, code: str) -> RegionalTagPolicyReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalTagPolicyReservation) -> None:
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

    def list(self) -> list[RegionalTagPolicyReservation]:
        out: list[RegionalTagPolicyReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_tag_policy_reservation_store() -> RegionalTagPolicyReservationStore:
    return MemoryRegionalTagPolicyReservationStore(items={}, order=[])


@dataclass
class CachedRegionalTagPolicyReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalTagPolicyReservationStore
    entries: dict[str, RegionalTagPolicyReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalTagPolicyReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalTagPolicyReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalTagPolicyReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalTagPolicyReservation]:
        return self.inner.list()


def new_cached_regional_tag_policy_reservation_store(
    inner: MemoryRegionalTagPolicyReservationStore,
    ttl: int,
    clock: Clock,
) -> RegionalTagPolicyReservationStore:
    return CachedRegionalTagPolicyReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalTagPolicyReservationQuery:
    """Selects regional tag policy reservations. Empty fields match all."""

    unit: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalTagPolicyReservation) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalTagPolicyReservation]) -> list[RegionalTagPolicyReservation]:
        matched: list[RegionalTagPolicyReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_tag_policy_reservations(
    store: RegionalTagPolicyReservationStore,
    query: RegionalTagPolicyReservationQuery,
) -> list[RegionalTagPolicyReservation]:
    return query.apply(store.list())


class RegionalTagPolicyReservationModifier(Protocol):
    """One step of the regional tag policy reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalTagPolicyReservation, value: float) -> float: ...


@dataclass
class MinimumRegionalTagPolicyReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalTagPolicyReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRegionalTagPolicyReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalTagPolicyReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class UnitRegionalTagPolicyReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: RegionalTagPolicyReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRegionalTagPolicyReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalTagPolicyReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalTagPolicyReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalTagPolicyReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalTagPolicyReservationDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: RegionalTagPolicyReservation, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class RegionalTagPolicyReservationEngine:
    """Runs the regional tag policy reservation steps in order and keeps a trace of each."""

    steps: list[RegionalTagPolicyReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalTagPolicyReservation) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalTagPolicyReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_tag_policy_reservation_engine() -> RegionalTagPolicyReservationEngine:
    return RegionalTagPolicyReservationEngine(
        steps=[MinimumRegionalTagPolicyReservationAdjuster(minimum=5.1), CapRegionalTagPolicyReservationAdjuster(cap=16624.0), UnitRegionalTagPolicyReservationAdjuster(factors={"south": 1.3, "west": 1.06, "central": 0.84}), PercentRegionalTagPolicyReservationAdjuster(percent=-1.5), RoundingRegionalTagPolicyReservationAdjuster(step=0.05), RegionalTagPolicyReservationDiscountOffsetAdjuster(weight=0.63)],
        trace=[],
        floor=1.1,
        ceiling=41550.3,
    )


@dataclass
class RegionalTagPolicyReservationView:
    """How screens and exports show a regional tag policy reservation."""

    code: str
    name_text: str
    floor_value: str
    archived: str
    expires_at_text: str
    unit_text: str
    discount: str
    status_label: str


def to_regional_tag_policy_reservation_view(item: RegionalTagPolicyReservation) -> RegionalTagPolicyReservationView:
    return RegionalTagPolicyReservationView(
        code=truncate(item.code, 80),
        name_text=item.name,
        floor_value=format(item.floor_value, ".2f"),
        archived=f"{item.archived}",
        expires_at_text=str(item.expires_at),
        unit_text=item.unit,
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_tag_policy_reservation_views(
    items: list[RegionalTagPolicyReservation],
) -> list[RegionalTagPolicyReservationView]:
    views: list[RegionalTagPolicyReservationView] = []
    for item in items:
        views.append(to_regional_tag_policy_reservation_view(item))
    return views


def sum_regional_tag_policy_reservation_view(view: RegionalTagPolicyReservationView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_expires_at = int(view.expires_at_text)
    parsed_discount = float(view.discount)
    return parsed_floor_value + float(parsed_expires_at) + parsed_discount


@dataclass
class RegionalTagPolicyReservationService:
    """Moves regional tag policy reservations through their life cycle and keeps a journal of what it did."""

    store: RegionalTagPolicyReservationStore
    validator: RegionalTagPolicyReservationValidator
    clock: Clock
    journal: list[str]
    engine: RegionalTagPolicyReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional tag policy reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalTagPolicyReservationStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional tag policy reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalTagPolicyReservationStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional tag policy reservation {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_tag_policy_reservation_service(
    store: RegionalTagPolicyReservationStore,
    clock: Clock,
) -> RegionalTagPolicyReservationService:
    return RegionalTagPolicyReservationService(
        store=store,
        validator=default_regional_tag_policy_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_tag_policy_reservation_engine(),
    )


def regional_tag_policy_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26158.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26158.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_tag_policy_reservation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_scheduled_glossary_term_overrides_for_reservation(
    items: list[ScheduledGlossaryTermOverride],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_regional_tag_policy_reservations_from_override(
    items: list[ScheduledGlossaryTermOverride],
) -> list[RegionalTagPolicyReservation]:
    out: list[RegionalTagPolicyReservation] = []
    for item in items:
        derived = new_regional_tag_policy_reservation(item.code + "-draft", item.label())
        out.append(derived)
    return out


def plan_regional_tag_policy_reservation(item: RegionalTagPolicyReservation) -> float:
    return glossary_term_manifest_weight(3, True)
