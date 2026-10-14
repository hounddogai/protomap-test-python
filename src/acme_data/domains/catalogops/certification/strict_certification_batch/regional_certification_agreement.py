"""Regional certification agreements: the record, its validation rules, stores, calculation, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.domain_segment.adaptive_domain_segment import (
    adaptive_domain_segment_bucket,
)
from acme_data.domains.catalogops.domain.domain_segment.weighted_domain_summary import WeightedDomainSummary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class RegionalCertificationAgreementStatus(StrEnum):
    """Where a regional certification agreement is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalCertificationAgreement:
    """The record of a regional certification agreement and its current status."""

    code: str
    name: str
    revision: int
    ceiling: float
    external_ref: str
    approved: bool
    status: RegionalCertificationAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCertificationAgreementStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalCertificationAgreementStatus) -> bool:
        match self.status:
            case RegionalCertificationAgreementStatus.REQUESTED:
                match next_:
                    case RegionalCertificationAgreementStatus.REVOKED | RegionalCertificationAgreementStatus.EXPIRED:
                        return True
                return False
            case RegionalCertificationAgreementStatus.GRANTED:
                match next_:
                    case RegionalCertificationAgreementStatus.REVOKED:
                        return True
                return False
            case RegionalCertificationAgreementStatus.REVOKED:
                return next_ == RegionalCertificationAgreementStatus.EXPIRED
        return False

    def move_to(self, next_: RegionalCertificationAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional certification agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_volume(self) -> float:
        return round(self.ceiling * float(self.revision), 2)

    def copy(self) -> RegionalCertificationAgreement:
        return RegionalCertificationAgreement(
            code=self.code,
            name=self.name,
            revision=self.revision,
            ceiling=self.ceiling,
            external_ref=self.external_ref,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_certification_agreement(code: str, name: str) -> RegionalCertificationAgreement:
    """Starts a regional certification agreement in status requested."""
    return RegionalCertificationAgreement(
        code=code,
        name=name,
        revision=0,
        ceiling=0.0,
        external_ref="",
        approved=False,
        status=RegionalCertificationAgreementStatus.REQUESTED,
    )


class RegionalCertificationAgreementRule(Protocol):
    """A rule a regional certification agreement must pass. Check returns its problems, or none."""

    def check(self, item: RegionalCertificationAgreement) -> list[str]: ...


@dataclass
class RegionalCertificationAgreementCodeLengthRule:
    max_length: int

    def check(self, item: RegionalCertificationAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCertificationAgreementCeilingRangeRule:
    min: float
    max: float

    def check(self, item: RegionalCertificationAgreement) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalCertificationAgreementApprovedGuardRule:
    limit: int

    def check(self, item: RegionalCertificationAgreement) -> list[str]:
        if item.approved and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while approved"]
        return []


@dataclass
class RegionalCertificationAgreementRequiredExternalRefRule:
    message: str

    def check(self, item: RegionalCertificationAgreement) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCertificationAgreementValidator:
    """Runs every rule of a regional certification agreement."""

    rules: list[RegionalCertificationAgreementRule]

    def validate(self, item: RegionalCertificationAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalCertificationAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalCertificationAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_certification_agreement_validator() -> RegionalCertificationAgreementValidator:
    return RegionalCertificationAgreementValidator(
        rules=[RegionalCertificationAgreementCodeLengthRule(max_length=86400), RegionalCertificationAgreementCeilingRangeRule(min=9.6, max=1638.2), RegionalCertificationAgreementApprovedGuardRule(limit=16), RegionalCertificationAgreementRequiredExternalRefRule(message="regional certification agreement needs an entry")],
    )


class RegionalCertificationAgreementStore(Protocol):
    """Keeps regional certification agreements by code."""

    def find(self, code: str) -> RegionalCertificationAgreement | None: ...

    def save(self, item: RegionalCertificationAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalCertificationAgreement]: ...


@dataclass
class MemoryRegionalCertificationAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalCertificationAgreement]
    order: list[str]

    def find(self, code: str) -> RegionalCertificationAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalCertificationAgreement) -> None:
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

    def list(self) -> list[RegionalCertificationAgreement]:
        out: list[RegionalCertificationAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_certification_agreement_store() -> RegionalCertificationAgreementStore:
    return MemoryRegionalCertificationAgreementStore(items={}, order=[])


@dataclass
class CachedRegionalCertificationAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalCertificationAgreementStore
    entries: dict[str, RegionalCertificationAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalCertificationAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalCertificationAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalCertificationAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalCertificationAgreement]:
        return self.inner.list()


def new_cached_regional_certification_agreement_store(
    inner: MemoryRegionalCertificationAgreementStore,
    ttl: int,
    clock: Clock,
) -> RegionalCertificationAgreementStore:
    return CachedRegionalCertificationAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalCertificationAgreementQuery:
    """Selects regional certification agreements. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalCertificationAgreement) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalCertificationAgreement]) -> list[RegionalCertificationAgreement]:
        matched: list[RegionalCertificationAgreement] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_certification_agreements(
    store: RegionalCertificationAgreementStore,
    query: RegionalCertificationAgreementQuery,
) -> list[RegionalCertificationAgreement]:
    return query.apply(store.list())


class RegionalCertificationAgreementStep(Protocol):
    """One step of the regional certification agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalCertificationAgreement, value: float) -> float: ...


@dataclass
class PercentRegionalCertificationAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalCertificationAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRegionalCertificationAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalCertificationAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameRegionalCertificationAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RegionalCertificationAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRegionalCertificationAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalCertificationAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRegionalCertificationAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalCertificationAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalCertificationAgreementEngine:
    """Runs the regional certification agreement steps in order and keeps a trace of each."""

    steps: list[RegionalCertificationAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalCertificationAgreement) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[RegionalCertificationAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_certification_agreement_engine(flags: Registry) -> RegionalCertificationAgreementEngine:
    return RegionalCertificationAgreementEngine(
        steps=[PercentRegionalCertificationAgreementAdjuster(percent=-17.0), MinimumRegionalCertificationAgreementAdjuster(minimum=33.4), NameRegionalCertificationAgreementAdjuster(factors={"online": 1.24}), CapRegionalCertificationAgreementAdjuster(cap=31236.0), FlaggedRegionalCertificationAgreementAdjuster(flags=flags, flag="regional-certification-agreement-weighted", percent=-0.3)],
        trace=[],
        floor=4.3,
        ceiling=35408.7,
    )


@dataclass
class RegionalCertificationAgreementManager:
    """Moves regional certification agreements through their life cycle and keeps a journal of what it did."""

    store: RegionalCertificationAgreementStore
    validator: RegionalCertificationAgreementValidator
    clock: Clock
    journal: list[str]
    engine: RegionalCertificationAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional certification agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalCertificationAgreementStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional certification agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalCertificationAgreementStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional certification agreement {code} not found")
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


def new_regional_certification_agreement_manager(
    store: RegionalCertificationAgreementStore,
    clock: Clock,
    flags: Registry,
) -> RegionalCertificationAgreementManager:
    return RegionalCertificationAgreementManager(
        store=store,
        validator=default_regional_certification_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_certification_agreement_engine(flags),
    )


def classify_regional_certification_agreement(score: float) -> str:
    """Names the band a regional certification agreement score falls in."""
    if score < 8.2:
        return "medium"
    if score < 89.6:
        return "elevated"
    return "low"


def regional_certification_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_weighted_domain_summaries_for_agreement(items: list[WeightedDomainSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_regional_certification_agreements_from_summary(
    items: list[WeightedDomainSummary],
) -> list[RegionalCertificationAgreement]:
    out: list[RegionalCertificationAgreement] = []
    for item in items:
        derived = new_regional_certification_agreement(item.code + "-plan", item.label())
        out.append(derived)
    return out


def rank_regional_certification_agreement(item: RegionalCertificationAgreement) -> str:
    return adaptive_domain_segment_bucket(item.net_volume())
