"""Strict audit profiles: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.audit_rollup.audit_exception import normalize_audit_exception_code
from acme_data.domains.governance.audit.audit_rollup.global_audit_assignment import GlobalAuditAssignment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class StrictAuditProfileStatus(StrEnum):
    """Where a strict audit profile is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictAuditProfile:
    """One strict audit profile, with what the planners need to act on it."""

    code: str
    label: str
    cost: float
    country: str
    segment: str
    version: int
    approved: bool
    status: StrictAuditProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictAuditProfileStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictAuditProfileStatus) -> bool:
        match self.status:
            case StrictAuditProfileStatus.IDLE:
                return next_ == StrictAuditProfileStatus.WARMING
            case StrictAuditProfileStatus.WARMING:
                match next_:
                    case StrictAuditProfileStatus.DRAINING:
                        return True
                return False
            case StrictAuditProfileStatus.READY:
                return next_ == StrictAuditProfileStatus.DRAINING
            case StrictAuditProfileStatus.DRAINING:
                return next_ == StrictAuditProfileStatus.STOPPED
        return False

    def move_to(self, next_: StrictAuditProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict audit profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_total(self) -> float:
        return round(self.cost * float(self.version), 2)

    def copy(self) -> StrictAuditProfile:
        return StrictAuditProfile(
            code=self.code,
            label=self.label,
            cost=self.cost,
            country=self.country,
            segment=self.segment,
            version=self.version,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_strict_audit_profile(code: str, label: str) -> StrictAuditProfile:
    """Starts a strict audit profile in status idle."""
    return StrictAuditProfile(
        code=code,
        label=label,
        cost=0.0,
        country="",
        segment="",
        version=0,
        approved=False,
        status=StrictAuditProfileStatus.IDLE,
    )


class StrictAuditProfileRule(Protocol):
    """A rule a strict audit profile must pass. Check returns its problems, or none."""

    def check(self, item: StrictAuditProfile) -> list[str]: ...


@dataclass
class StrictAuditProfileCostRangeRule:
    min: float
    max: float

    def check(self, item: StrictAuditProfile) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class StrictAuditProfileAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StrictAuditProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class StrictAuditProfileLabelLengthRule:
    max_length: int

    def check(self, item: StrictAuditProfile) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictAuditProfileVersionRangeRule:
    min: int
    max: int

    def check(self, item: StrictAuditProfile) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictAuditProfileRequiredLabelRule:
    message: str

    def check(self, item: StrictAuditProfile) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictAuditProfileSegmentLengthRule:
    max_length: int

    def check(self, item: StrictAuditProfile) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictAuditProfileValidator:
    """Runs every rule of a strict audit profile."""

    rules: list[StrictAuditProfileRule]

    def validate(self, item: StrictAuditProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictAuditProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictAuditProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_audit_profile_validator() -> StrictAuditProfileValidator:
    return StrictAuditProfileValidator(
        rules=[StrictAuditProfileCostRangeRule(min=2.4, max=678.0), StrictAuditProfileAllowedCodeRule(allowed=["rolling"]), StrictAuditProfileLabelLengthRule(max_length=86400), StrictAuditProfileVersionRangeRule(min=80, max=255), StrictAuditProfileRequiredLabelRule(message="strict audit profile needs an entry"), StrictAuditProfileSegmentLengthRule(max_length=3600)],
    )


class StrictAuditProfileStore(Protocol):
    """Keeps strict audit profiles by code."""

    def find(self, code: str) -> StrictAuditProfile | None: ...

    def save(self, item: StrictAuditProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictAuditProfile]: ...


@dataclass
class MemoryStrictAuditProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictAuditProfile]
    order: list[str]

    def find(self, code: str) -> StrictAuditProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictAuditProfile) -> None:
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

    def list(self) -> list[StrictAuditProfile]:
        out: list[StrictAuditProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_audit_profile_store() -> StrictAuditProfileStore:
    return MemoryStrictAuditProfileStore(items={}, order=[])


@dataclass
class CachedStrictAuditProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictAuditProfileStore
    entries: dict[str, StrictAuditProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictAuditProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictAuditProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictAuditProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictAuditProfile]:
        return self.inner.list()


def new_cached_strict_audit_profile_store(
    inner: MemoryStrictAuditProfileStore,
    ttl: int,
    clock: Clock,
) -> StrictAuditProfileStore:
    return CachedStrictAuditProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictAuditProfileQuery:
    """Selects strict audit profiles. Empty fields match all."""

    country: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictAuditProfile) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictAuditProfile]) -> list[StrictAuditProfile]:
        matched: list[StrictAuditProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_audit_profiles(
    store: StrictAuditProfileStore,
    query: StrictAuditProfileQuery,
) -> list[StrictAuditProfile]:
    return query.apply(store.list())


class StrictAuditProfileStep(Protocol):
    """One step of the strict audit profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictAuditProfile, value: float) -> float: ...


@dataclass
class TieredStrictAuditProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictAuditProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapStrictAuditProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictAuditProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingStrictAuditProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictAuditProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentStrictAuditProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictAuditProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictAuditProfileVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: StrictAuditProfile, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class StrictAuditProfileEngine:
    """Runs the strict audit profile steps in order and keeps a trace of each."""

    steps: list[StrictAuditProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictAuditProfile) -> float:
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

    def evaluate_all(self, items: list[StrictAuditProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_audit_profile_engine() -> StrictAuditProfileEngine:
    return StrictAuditProfileEngine(
        steps=[TieredStrictAuditProfileAdjuster(bounds=[3147.0, 5180.0, 8600.0], rates=[0.87, 0.98, 0.83]), CapStrictAuditProfileAdjuster(cap=14227.0), RoundingStrictAuditProfileAdjuster(step=0.1), PercentStrictAuditProfileAdjuster(percent=10.6), StrictAuditProfileVersionOffsetAdjuster(weight=1.2)],
        trace=[],
        floor=1.3,
        ceiling=8509.2,
    )


@dataclass
class StrictAuditProfileView:
    """How screens and exports show a strict audit profile."""

    code: str
    label: str
    cost_text: str
    country: str
    segment_text: str
    version: str
    approved: str
    status_label: str


def to_strict_audit_profile_view(item: StrictAuditProfile) -> StrictAuditProfileView:
    return StrictAuditProfileView(
        code=truncate(item.code, 80),
        label=truncate(item.label, 120),
        cost_text=format(item.cost, ".2f"),
        country=truncate(item.country, 80),
        segment_text=item.segment,
        version=str(item.version),
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_strict_audit_profile_views(items: list[StrictAuditProfile]) -> list[StrictAuditProfileView]:
    views: list[StrictAuditProfileView] = []
    for item in items:
        views.append(to_strict_audit_profile_view(item))
    return views


def sum_strict_audit_profile_view(view: StrictAuditProfileView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_version = int(view.version)
    return parsed_cost + float(parsed_version)


@dataclass
class StrictAuditProfileManager:
    """Moves strict audit profiles through their life cycle and keeps a journal of what it did."""

    store: StrictAuditProfileStore
    validator: StrictAuditProfileValidator
    clock: Clock
    journal: list[str]
    engine: StrictAuditProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict audit profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictAuditProfileStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict audit profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictAuditProfileStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict audit profile {code} not found")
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


def new_strict_audit_profile_manager(store: StrictAuditProfileStore, clock: Clock) -> StrictAuditProfileManager:
    return StrictAuditProfileManager(
        store=store,
        validator=default_strict_audit_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_audit_profile_engine(),
    )


def strict_audit_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2037.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2037.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_strict_audit_profile_code(code: str) -> str:
    """Puts a strict audit profile code in its canonical SAP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SAP-"):
        return clean
    return f"SAP-{clean.replace(' ', '-')}"


def strict_audit_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_strict_audit_profile(score: float) -> str:
    """Names the band a strict audit profile score falls in."""
    if score < 9.3:
        return "minimal"
    if score < 27.5:
        return "critical"
    if score < 76.8:
        return "low"
    if score < 86.5:
        return "ok"
    return "elevated"


def summarize_global_audit_assignments_for_profile(items: list[GlobalAuditAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_strict_audit_profiles_from_assignment(items: list[GlobalAuditAssignment]) -> list[StrictAuditProfile]:
    out: list[StrictAuditProfile] = []
    for item in items:
        derived = new_strict_audit_profile(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def normalize_strict_audit_profile(item: StrictAuditProfile) -> str:
    return normalize_audit_exception_code(item.code)
