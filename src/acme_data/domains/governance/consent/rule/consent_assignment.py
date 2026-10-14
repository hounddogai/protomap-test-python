"""Consent assignments: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ConsentAssignmentStatus(StrEnum):
    """Where a consent assignment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ConsentAssignment:
    """A consent assignment. Its code is unique within a tenant."""

    code: str
    label: str
    owner_team: str
    window_days: int
    approved: bool
    currency: str
    bytes_scanned: int
    threshold: float
    phone: str
    category: str
    external_ref: str
    status: ConsentAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentAssignmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ConsentAssignmentStatus) -> bool:
        match self.status:
            case ConsentAssignmentStatus.IDLE:
                return next_ == ConsentAssignmentStatus.READY or next_ == ConsentAssignmentStatus.DRAINING
            case ConsentAssignmentStatus.WARMING:
                return next_ == ConsentAssignmentStatus.READY or next_ == ConsentAssignmentStatus.STOPPED
            case ConsentAssignmentStatus.READY:
                return next_ == ConsentAssignmentStatus.STOPPED
            case ConsentAssignmentStatus.DRAINING:
                return next_ == ConsentAssignmentStatus.STOPPED
        return False

    def move_to(self, next_: ConsentAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'consent assignment'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.bytes_scanned) - self.threshold, 2)

    def copy(self) -> ConsentAssignment:
        return ConsentAssignment(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            window_days=self.window_days,
            approved=self.approved,
            currency=self.currency,
            bytes_scanned=self.bytes_scanned,
            threshold=self.threshold,
            phone=self.phone,
            category=self.category,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_consent_assignment(code: str, label: str) -> ConsentAssignment:
    """Starts a consent assignment in status idle."""
    return ConsentAssignment(
        code=code,
        label=label,
        owner_team="",
        window_days=0,
        approved=False,
        currency="",
        bytes_scanned=0,
        threshold=0.0,
        phone="",
        category="",
        external_ref="",
        status=ConsentAssignmentStatus.IDLE,
    )


class ConsentAssignmentRule(Protocol):
    """A rule a consent assignment must pass. Check returns its problems, or none."""

    def check(self, item: ConsentAssignment) -> list[str]: ...


@dataclass
class ConsentAssignmentRequiredOwnerTeamRule:
    message: str

    def check(self, item: ConsentAssignment) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentAssignmentRequiredLabelRule:
    message: str

    def check(self, item: ConsentAssignment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: ConsentAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentAssignmentValidator:
    """Runs every rule of a consent assignment."""

    rules: list[ConsentAssignmentRule]

    def validate(self, item: ConsentAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsentAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_assignment_validator() -> ConsentAssignmentValidator:
    return ConsentAssignmentValidator(
        rules=[ConsentAssignmentRequiredOwnerTeamRule(message="consent assignment needs an entry"), ConsentAssignmentRequiredLabelRule(message="consent assignment needs a value"), ConsentAssignmentCodeLengthRule(max_length=3600)],
    )


class ConsentAssignmentStore(Protocol):
    """Keeps consent assignments by code."""

    def find(self, code: str) -> ConsentAssignment | None: ...

    def save(self, item: ConsentAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentAssignment]: ...


@dataclass
class MemoryConsentAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentAssignment]
    order: list[str]

    def find(self, code: str) -> ConsentAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentAssignment) -> None:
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

    def list(self) -> list[ConsentAssignment]:
        out: list[ConsentAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_assignment_store() -> ConsentAssignmentStore:
    return MemoryConsentAssignmentStore(items={}, order=[])


@dataclass
class CachedConsentAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentAssignmentStore
    entries: dict[str, ConsentAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentAssignment]:
        return self.inner.list()


def new_cached_consent_assignment_store(
    inner: MemoryConsentAssignmentStore,
    ttl: int,
    clock: Clock,
) -> ConsentAssignmentStore:
    return CachedConsentAssignmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentAssignmentQuery:
    """Selects consent assignments. Empty fields match all."""

    owner_team: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentAssignment) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentAssignment]) -> list[ConsentAssignment]:
        matched: list[ConsentAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_assignments(
    store: ConsentAssignmentStore,
    query: ConsentAssignmentQuery,
) -> list[ConsentAssignment]:
    return query.apply(store.list())


class ConsentAssignmentFactor(Protocol):
    """One step of the consent assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentAssignment, value: float) -> float: ...


@dataclass
class PercentConsentAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsentAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamConsentAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ConsentAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapConsentAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsentAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredConsentAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsentAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingConsentAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsentAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ConsentAssignmentWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: ConsentAssignment, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class ConsentAssignmentEngine:
    """Runs the consent assignment steps in order and keeps a trace of each."""

    steps: list[ConsentAssignmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConsentAssignment) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[ConsentAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_consent_assignment_engine() -> ConsentAssignmentEngine:
    return ConsentAssignmentEngine(
        steps=[PercentConsentAssignmentAdjuster(percent=-7.8), OwnerTeamConsentAssignmentAdjuster(factors={"retail": 1.22, "north": 0.72, "central": 1.02}), CapConsentAssignmentAdjuster(cap=45223.0), TieredConsentAssignmentAdjuster(bounds=[4062.0, 4671.0], rates=[0.88, 0.92]), RoundingConsentAssignmentAdjuster(step=0.5), ConsentAssignmentWindowDaysOffsetAdjuster(weight=1.35)],
        trace=[],
        floor=2.4,
        ceiling=9088.9,
    )


def classify_consent_assignment(score: float) -> str:
    """Names the band a consent assignment score falls in."""
    if score < 56.9:
        return "watch"
    if score < 63.9:
        return "ok"
    return "minimal"


def normalize_consent_assignment_code(code: str) -> str:
    """Puts a consent assignment code in its canonical CA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CA-"):
        return clean
    return f"CA-{clean.replace(' ', '-')}"


def consent_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
