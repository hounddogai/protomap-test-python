"""Primary storage tier agreements: the record, its validation rules, stores, calculation, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class PrimaryStorageTierAgreementStatus(StrEnum):
    """Where a primary storage tier agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryStorageTierAgreement:
    """The record of a primary storage tier agreement and its current status."""

    code: str
    label: str
    summary: str
    external_ref: str
    locale: str
    feature_name: str
    country: str
    owner_team: str
    threshold: float
    grace_days: int
    status: PrimaryStorageTierAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryStorageTierAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryStorageTierAgreementStatus) -> bool:
        match self.status:
            case PrimaryStorageTierAgreementStatus.OPEN:
                match next_:
                    case PrimaryStorageTierAgreementStatus.IN_REVIEW | PrimaryStorageTierAgreementStatus.REOPENED:
                        return True
                return False
            case PrimaryStorageTierAgreementStatus.IN_REVIEW:
                return next_ == PrimaryStorageTierAgreementStatus.RESOLVED or next_ == PrimaryStorageTierAgreementStatus.REOPENED
            case PrimaryStorageTierAgreementStatus.RESOLVED:
                return next_ == PrimaryStorageTierAgreementStatus.REOPENED or next_ == PrimaryStorageTierAgreementStatus.ARCHIVED
            case PrimaryStorageTierAgreementStatus.REOPENED:
                match next_:
                    case PrimaryStorageTierAgreementStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryStorageTierAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary storage tier agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'primary storage tier agreement'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.threshold * float(self.grace_days), 2)

    def copy(self) -> PrimaryStorageTierAgreement:
        return PrimaryStorageTierAgreement(
            code=self.code,
            label=self.label,
            summary=self.summary,
            external_ref=self.external_ref,
            locale=self.locale,
            feature_name=self.feature_name,
            country=self.country,
            owner_team=self.owner_team,
            threshold=self.threshold,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_primary_storage_tier_agreement(code: str, label: str) -> PrimaryStorageTierAgreement:
    """Starts a primary storage tier agreement in status open."""
    return PrimaryStorageTierAgreement(
        code=code,
        label=label,
        summary="",
        external_ref="",
        locale="",
        feature_name="",
        country="",
        owner_team="",
        threshold=0.0,
        grace_days=0,
        status=PrimaryStorageTierAgreementStatus.OPEN,
    )


class PrimaryStorageTierAgreementRule(Protocol):
    """A rule a primary storage tier agreement must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryStorageTierAgreement) -> list[str]: ...


@dataclass
class PrimaryStorageTierAgreementThresholdRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryStorageTierAgreement) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryStorageTierAgreementGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryStorageTierAgreement) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class PrimaryStorageTierAgreementRequiredLabelRule:
    message: str

    def check(self, item: PrimaryStorageTierAgreement) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryStorageTierAgreementValidator:
    """Runs every rule of a primary storage tier agreement."""

    rules: list[PrimaryStorageTierAgreementRule]

    def validate(self, item: PrimaryStorageTierAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryStorageTierAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryStorageTierAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_storage_tier_agreement_validator() -> PrimaryStorageTierAgreementValidator:
    return PrimaryStorageTierAgreementValidator(
        rules=[PrimaryStorageTierAgreementThresholdRangeRule(min=1.8, max=2295.9), PrimaryStorageTierAgreementGraceDaysRangeRule(min=32, max=86400), PrimaryStorageTierAgreementRequiredLabelRule(message="primary storage tier agreement needs an entry")],
    )


class PrimaryStorageTierAgreementStore(Protocol):
    """Keeps primary storage tier agreements by code."""

    def find(self, code: str) -> PrimaryStorageTierAgreement | None: ...

    def save(self, item: PrimaryStorageTierAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryStorageTierAgreement]: ...


@dataclass
class MemoryPrimaryStorageTierAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryStorageTierAgreement]
    order: list[str]

    def find(self, code: str) -> PrimaryStorageTierAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryStorageTierAgreement) -> None:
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

    def list(self) -> list[PrimaryStorageTierAgreement]:
        out: list[PrimaryStorageTierAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_storage_tier_agreement_store() -> PrimaryStorageTierAgreementStore:
    return MemoryPrimaryStorageTierAgreementStore(items={}, order=[])


@dataclass
class CachedPrimaryStorageTierAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryStorageTierAgreementStore
    entries: dict[str, PrimaryStorageTierAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryStorageTierAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryStorageTierAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryStorageTierAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryStorageTierAgreement]:
        return self.inner.list()


def new_cached_primary_storage_tier_agreement_store(
    inner: MemoryPrimaryStorageTierAgreementStore,
    ttl: int,
    clock: Clock,
) -> PrimaryStorageTierAgreementStore:
    return CachedPrimaryStorageTierAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryStorageTierAgreementQuery:
    """Selects primary storage tier agreements. Empty fields match all."""

    locale: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryStorageTierAgreement) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryStorageTierAgreement]) -> list[PrimaryStorageTierAgreement]:
        matched: list[PrimaryStorageTierAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_storage_tier_agreements(
    store: PrimaryStorageTierAgreementStore,
    query: PrimaryStorageTierAgreementQuery,
) -> list[PrimaryStorageTierAgreement]:
    return query.apply(store.list())


class PrimaryStorageTierAgreementFactor(Protocol):
    """One step of the primary storage tier agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryStorageTierAgreement, value: float) -> float: ...


@dataclass
class RoundingPrimaryStorageTierAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryStorageTierAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPrimaryStorageTierAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryStorageTierAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LocalePrimaryStorageTierAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: PrimaryStorageTierAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryStorageTierAgreementEngine:
    """Runs the primary storage tier agreement steps in order and keeps a trace of each."""

    steps: list[PrimaryStorageTierAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryStorageTierAgreement) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryStorageTierAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_storage_tier_agreement_engine() -> PrimaryStorageTierAgreementEngine:
    return PrimaryStorageTierAgreementEngine(
        steps=[RoundingPrimaryStorageTierAgreementAdjuster(step=0.5), CapPrimaryStorageTierAgreementAdjuster(cap=24126.0), LocalePrimaryStorageTierAgreementAdjuster(factors={"west": 1.3})],
        trace=[],
        floor=0.8,
        ceiling=29782.8,
    )


@dataclass
class PrimaryStorageTierAgreementDesk:
    """Moves primary storage tier agreements through their life cycle and keeps a journal of what it did."""

    store: PrimaryStorageTierAgreementStore
    validator: PrimaryStorageTierAgreementValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryStorageTierAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary storage tier agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryStorageTierAgreementStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary storage tier agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryStorageTierAgreementStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary storage tier agreement {code} not found")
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


def new_primary_storage_tier_agreement_desk(
    store: PrimaryStorageTierAgreementStore,
    clock: Clock,
) -> PrimaryStorageTierAgreementDesk:
    return PrimaryStorageTierAgreementDesk(
        store=store,
        validator=default_primary_storage_tier_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_storage_tier_agreement_engine(),
    )


def normalize_primary_storage_tier_agreement_code(code: str) -> str:
    """Puts a primary storage tier agreement code in its canonical PSTA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSTA-"):
        return clean
    return f"PSTA-{clean.replace(' ', '-')}"


def classify_primary_storage_tier_agreement(score: float) -> str:
    """Names the band a primary storage tier agreement score falls in."""
    if score < 51.4:
        return "low"
    if score < 82.9:
        return "elevated"
    return "high"


def primary_storage_tier_agreement_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
