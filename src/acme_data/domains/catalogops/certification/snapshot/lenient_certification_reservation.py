"""Lenient certification reservations: the record, its validation rules, stores, calculation, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.classification_baseline.default_classification_review import (
    DefaultClassificationReview,
)
from acme_data.domains.catalogops.classification.classification_baseline.default_classification_rule import (
    default_classification_rule_weight,
)
from acme_data.domains.catalogops.glossary_term.threshold.glossary_term_threshold import GlossaryTermThreshold
from acme_data.domains.catalogops.glossary_term.threshold.strict_glossary_term_proposal import (
    strict_glossary_term_proposal_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientCertificationReservationStatus(StrEnum):
    """Where a lenient certification reservation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientCertificationReservation:
    """A lenient certification reservation as the certification team keeps it."""

    code: str
    label: str
    score: float
    capacity: int
    grace_days: int
    floor_value: float
    cost: float
    status: LenientCertificationReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientCertificationReservationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientCertificationReservationStatus) -> bool:
        match self.status:
            case LenientCertificationReservationStatus.CREATED:
                match next_:
                    case LenientCertificationReservationStatus.VALIDATED | LenientCertificationReservationStatus.PUBLISHED:
                        return True
                return False
            case LenientCertificationReservationStatus.VALIDATED:
                match next_:
                    case LenientCertificationReservationStatus.PUBLISHED | LenientCertificationReservationStatus.RETIRED:
                        return True
                return False
            case LenientCertificationReservationStatus.PUBLISHED:
                return next_ == LenientCertificationReservationStatus.RETIRED
        return False

    def move_to(self, next_: LenientCertificationReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient certification reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'lenient certification reservation'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.score - self.floor_value, 2)

    def copy(self) -> LenientCertificationReservation:
        return LenientCertificationReservation(
            code=self.code,
            label=self.label,
            score=self.score,
            capacity=self.capacity,
            grace_days=self.grace_days,
            floor_value=self.floor_value,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_certification_reservation(code: str, label: str) -> LenientCertificationReservation:
    """Starts a lenient certification reservation in status created."""
    return LenientCertificationReservation(
        code=code,
        label=label,
        score=0.0,
        capacity=0,
        grace_days=0,
        floor_value=0.0,
        cost=0.0,
        status=LenientCertificationReservationStatus.CREATED,
    )


class LenientCertificationReservationRule(Protocol):
    """A rule a lenient certification reservation must pass. Check returns its problems, or none."""

    def check(self, item: LenientCertificationReservation) -> list[str]: ...


@dataclass
class LenientCertificationReservationCodePrefixRule:
    prefix: str

    def check(self, item: LenientCertificationReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientCertificationReservationRequiredCodeRule:
    message: str

    def check(self, item: LenientCertificationReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCertificationReservationLabelLengthRule:
    max_length: int

    def check(self, item: LenientCertificationReservation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientCertificationReservationGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: LenientCertificationReservation) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class LenientCertificationReservationCapacityRangeRule:
    min: int
    max: int

    def check(self, item: LenientCertificationReservation) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class LenientCertificationReservationAllowedLabelRule:
    allowed: list[str]

    def check(self, item: LenientCertificationReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is blocked"]
        return []


@dataclass
class LenientCertificationReservationValidator:
    """Runs every rule of a lenient certification reservation."""

    rules: list[LenientCertificationReservationRule]

    def validate(self, item: LenientCertificationReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientCertificationReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientCertificationReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_certification_reservation_validator() -> LenientCertificationReservationValidator:
    return LenientCertificationReservationValidator(
        rules=[LenientCertificationReservationCodePrefixRule(prefix="ACM"), LenientCertificationReservationRequiredCodeRule(message="lenient certification reservation needs an entry"), LenientCertificationReservationLabelLengthRule(max_length=64), LenientCertificationReservationGraceDaysRangeRule(min=64, max=64), LenientCertificationReservationCapacityRangeRule(min=80, max=120), LenientCertificationReservationAllowedLabelRule(allowed=["pending", "adaptive", "tiered"])],
    )


class LenientCertificationReservationStore(Protocol):
    """Keeps lenient certification reservations by code."""

    def find(self, code: str) -> LenientCertificationReservation | None: ...

    def save(self, item: LenientCertificationReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientCertificationReservation]: ...


@dataclass
class MemoryLenientCertificationReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientCertificationReservation]
    order: list[str]

    def find(self, code: str) -> LenientCertificationReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientCertificationReservation) -> None:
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

    def list(self) -> list[LenientCertificationReservation]:
        out: list[LenientCertificationReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_certification_reservation_store() -> LenientCertificationReservationStore:
    return MemoryLenientCertificationReservationStore(items={}, order=[])


@dataclass
class CachedLenientCertificationReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientCertificationReservationStore
    entries: dict[str, LenientCertificationReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientCertificationReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientCertificationReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientCertificationReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientCertificationReservation]:
        return self.inner.list()


def new_cached_lenient_certification_reservation_store(
    inner: MemoryLenientCertificationReservationStore,
    ttl: int,
    clock: Clock,
) -> LenientCertificationReservationStore:
    return CachedLenientCertificationReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientCertificationReservationQuery:
    """Selects lenient certification reservations. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientCertificationReservation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientCertificationReservation]) -> list[LenientCertificationReservation]:
        matched: list[LenientCertificationReservation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_certification_reservations(
    store: LenientCertificationReservationStore,
    query: LenientCertificationReservationQuery,
) -> list[LenientCertificationReservation]:
    return query.apply(store.list())


class LenientCertificationReservationModifier(Protocol):
    """One step of the lenient certification reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientCertificationReservation, value: float) -> float: ...


@dataclass
class FlaggedLenientCertificationReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientCertificationReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLenientCertificationReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientCertificationReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingLenientCertificationReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientCertificationReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientCertificationReservationCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: LenientCertificationReservation, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class MinimumLenientCertificationReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientCertificationReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLenientCertificationReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientCertificationReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientCertificationReservationEngine:
    """Runs the lenient certification reservation steps in order and keeps a trace of each."""

    steps: list[LenientCertificationReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientCertificationReservation) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[LenientCertificationReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_certification_reservation_engine(flags: Registry) -> LenientCertificationReservationEngine:
    return LenientCertificationReservationEngine(
        steps=[FlaggedLenientCertificationReservationAdjuster(flags=flags, flag="lenient-certification-reservation-default", percent=0.7), TieredLenientCertificationReservationAdjuster(bounds=[1960.0, 3261.0, 9953.0], rates=[1.17, 1.0, 0.95]), RoundingLenientCertificationReservationAdjuster(step=5.0), LenientCertificationReservationCapacityOffsetAdjuster(weight=1.71), MinimumLenientCertificationReservationAdjuster(minimum=4.5), CapLenientCertificationReservationAdjuster(cap=38518.0)],
        trace=[],
        floor=1.6,
        ceiling=91028.8,
    )


@dataclass
class LenientCertificationReservationCoordinator:
    """Moves lenient certification reservations through their life cycle and keeps a journal of what it did."""

    store: LenientCertificationReservationStore
    validator: LenientCertificationReservationValidator
    clock: Clock
    journal: list[str]
    engine: LenientCertificationReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient certification reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientCertificationReservationStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient certification reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientCertificationReservationStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient certification reservation {code} not found")
        result = self.engine.run(item)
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


def new_lenient_certification_reservation_coordinator(
    store: LenientCertificationReservationStore,
    clock: Clock,
    flags: Registry,
) -> LenientCertificationReservationCoordinator:
    return LenientCertificationReservationCoordinator(
        store=store,
        validator=default_lenient_certification_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_certification_reservation_engine(flags),
    )


def classify_lenient_certification_reservation(score: float) -> str:
    """Names the band a lenient certification reservation score falls in."""
    if score < 43.6:
        return "ok"
    if score < 48.6:
        return "minimal"
    if score < 68.6:
        return "critical"
    return "watch"


def lenient_certification_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def probe_lenient_certification_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-certification-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_glossary_term_thresholds_for_reservation(items: list[GlossaryTermThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_lenient_certification_reservations_from_threshold(
    items: list[GlossaryTermThreshold],
) -> list[LenientCertificationReservation]:
    out: list[LenientCertificationReservation] = []
    for item in items:
        derived = new_lenient_certification_reservation(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_lenient_certification_reservation(item: LenientCertificationReservation) -> float:
    return strict_glossary_term_proposal_weight(3, True)


def summarize_default_classification_reviews_for_reservation(
    items: list[DefaultClassificationReview],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_lenient_certification_reservations_from_review(
    items: list[DefaultClassificationReview],
) -> list[LenientCertificationReservation]:
    out: list[LenientCertificationReservation] = []
    for item in items:
        derived = new_lenient_certification_reservation(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_lenient_certification_reservation(item: LenientCertificationReservation) -> float:
    return default_classification_rule_weight(1, True)
