"""Fallback domain agreements: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.allocation.tiered_glossary_term_quota import (
    normalize_tiered_glossary_term_quota_code,
)
from acme_data.domains.catalogops.glossary_term.allocation.weighted_glossary_term_proposal import (
    WeightedGlossaryTermProposal,
)
from acme_data.domains.catalogops.steward.review.default_steward_review import DefaultStewardReview
from acme_data.domains.catalogops.steward.review.pending_steward_profile import pending_steward_profile_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackDomainAgreementStatus(StrEnum):
    """Where a fallback domain agreement is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackDomainAgreement:
    """One fallback domain agreement, with what the planners need to act on it."""

    code: str
    title: str
    limit: int
    retries: int
    sequence: int
    schema_version: int
    attempts: int
    grace_days: int
    approved: bool
    status: FallbackDomainAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackDomainAgreementStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackDomainAgreementStatus) -> bool:
        match self.status:
            case FallbackDomainAgreementStatus.IDLE:
                match next_:
                    case FallbackDomainAgreementStatus.DRAINING:
                        return True
                return False
            case FallbackDomainAgreementStatus.WARMING:
                return next_ == FallbackDomainAgreementStatus.READY
            case FallbackDomainAgreementStatus.READY:
                match next_:
                    case FallbackDomainAgreementStatus.DRAINING | FallbackDomainAgreementStatus.STOPPED:
                        return True
                return False
            case FallbackDomainAgreementStatus.DRAINING:
                return next_ == FallbackDomainAgreementStatus.STOPPED
        return False

    def move_to(self, next_: FallbackDomainAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback domain agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_load(self) -> float:
        return round(float(self.schema_version) + float(self.sequence), 2)

    def copy(self) -> FallbackDomainAgreement:
        return FallbackDomainAgreement(
            code=self.code,
            title=self.title,
            limit=self.limit,
            retries=self.retries,
            sequence=self.sequence,
            schema_version=self.schema_version,
            attempts=self.attempts,
            grace_days=self.grace_days,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_domain_agreement(code: str, title: str) -> FallbackDomainAgreement:
    """Starts a fallback domain agreement in status idle."""
    return FallbackDomainAgreement(
        code=code,
        title=title,
        limit=0,
        retries=0,
        sequence=0,
        schema_version=0,
        attempts=0,
        grace_days=0,
        approved=False,
        status=FallbackDomainAgreementStatus.IDLE,
    )


class FallbackDomainAgreementRule(Protocol):
    """A rule a fallback domain agreement must pass. Check returns its problems, or none."""

    def check(self, item: FallbackDomainAgreement) -> list[str]: ...


@dataclass
class FallbackDomainAgreementAllowedTitleRule:
    allowed: list[str]

    def check(self, item: FallbackDomainAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is below minimum"]
        return []


@dataclass
class FallbackDomainAgreementSequenceRangeRule:
    min: int
    max: int

    def check(self, item: FallbackDomainAgreement) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class FallbackDomainAgreementCodeLengthRule:
    max_length: int

    def check(self, item: FallbackDomainAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDomainAgreementRequiredTitleRule:
    message: str

    def check(self, item: FallbackDomainAgreement) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDomainAgreementValidator:
    """Runs every rule of a fallback domain agreement."""

    rules: list[FallbackDomainAgreementRule]

    def validate(self, item: FallbackDomainAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackDomainAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackDomainAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_domain_agreement_validator() -> FallbackDomainAgreementValidator:
    return FallbackDomainAgreementValidator(
        rules=[FallbackDomainAgreementAllowedTitleRule(allowed=["global", "manual"]), FallbackDomainAgreementSequenceRangeRule(min=64, max=3600), FallbackDomainAgreementCodeLengthRule(max_length=3600), FallbackDomainAgreementRequiredTitleRule(message="fallback domain agreement needs an entry")],
    )


class FallbackDomainAgreementStore(Protocol):
    """Keeps fallback domain agreements by code."""

    def find(self, code: str) -> FallbackDomainAgreement | None: ...

    def save(self, item: FallbackDomainAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackDomainAgreement]: ...


@dataclass
class MemoryFallbackDomainAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackDomainAgreement]
    order: list[str]

    def find(self, code: str) -> FallbackDomainAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackDomainAgreement) -> None:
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

    def list(self) -> list[FallbackDomainAgreement]:
        out: list[FallbackDomainAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_domain_agreement_store() -> FallbackDomainAgreementStore:
    return MemoryFallbackDomainAgreementStore(items={}, order=[])


@dataclass
class CachedFallbackDomainAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackDomainAgreementStore
    entries: dict[str, FallbackDomainAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackDomainAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackDomainAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackDomainAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackDomainAgreement]:
        return self.inner.list()


def new_cached_fallback_domain_agreement_store(
    inner: MemoryFallbackDomainAgreementStore,
    ttl: int,
    clock: Clock,
) -> FallbackDomainAgreementStore:
    return CachedFallbackDomainAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackDomainAgreementQuery:
    """Selects fallback domain agreements. Empty fields match all."""

    title: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackDomainAgreement) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackDomainAgreement]) -> list[FallbackDomainAgreement]:
        matched: list[FallbackDomainAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_domain_agreements(
    store: FallbackDomainAgreementStore,
    query: FallbackDomainAgreementQuery,
) -> list[FallbackDomainAgreement]:
    return query.apply(store.list())


class FallbackDomainAgreementStep(Protocol):
    """One step of the fallback domain agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackDomainAgreement, value: float) -> float: ...


@dataclass
class FlaggedFallbackDomainAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackDomainAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackDomainAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackDomainAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredFallbackDomainAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackDomainAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapFallbackDomainAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackDomainAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackDomainAgreementSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: FallbackDomainAgreement, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class FallbackDomainAgreementEngine:
    """Runs the fallback domain agreement steps in order and keeps a trace of each."""

    steps: list[FallbackDomainAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackDomainAgreement) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[FallbackDomainAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_domain_agreement_engine(flags: Registry) -> FallbackDomainAgreementEngine:
    return FallbackDomainAgreementEngine(
        steps=[FlaggedFallbackDomainAgreementAdjuster(flags=flags, flag="fallback-domain-agreement-fallback", percent=-2.6), MinimumFallbackDomainAgreementAdjuster(minimum=40.7), TieredFallbackDomainAgreementAdjuster(bounds=[2756.0, 4627.0], rates=[1.06, 1.2]), CapFallbackDomainAgreementAdjuster(cap=1174.0), FallbackDomainAgreementSequenceOffsetAdjuster(weight=0.84)],
        trace=[],
        floor=2.4,
        ceiling=78267.8,
    )


@dataclass
class FallbackDomainAgreementReport:
    """Totals of fallback domain agreements by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_fallback_domain_agreement_report(
    title: str,
    items: list[FallbackDomainAgreement],
    clock: Clock,
) -> FallbackDomainAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return FallbackDomainAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackDomainAgreementWorkflow:
    """Moves fallback domain agreements through their life cycle and keeps a journal of what it did."""

    store: FallbackDomainAgreementStore
    validator: FallbackDomainAgreementValidator
    clock: Clock
    journal: list[str]
    engine: FallbackDomainAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback domain agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackDomainAgreementStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback domain agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackDomainAgreementStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback domain agreement {code} not found")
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


def new_fallback_domain_agreement_workflow(
    store: FallbackDomainAgreementStore,
    clock: Clock,
    flags: Registry,
) -> FallbackDomainAgreementWorkflow:
    return FallbackDomainAgreementWorkflow(
        store=store,
        validator=default_fallback_domain_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_domain_agreement_engine(flags),
    )


def normalize_fallback_domain_agreement_code(code: str) -> str:
    """Puts a fallback domain agreement code in its canonical FDA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FDA-"):
        return clean
    return f"FDA-{clean.replace(' ', '-')}"


def fallback_domain_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40948.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40948.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_fallback_domain_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_domain_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_default_steward_reviews_for_agreement(items: list[DefaultStewardReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_fallback_domain_agreements_from_review(
    items: list[DefaultStewardReview],
) -> list[FallbackDomainAgreement]:
    out: list[FallbackDomainAgreement] = []
    for item in items:
        derived = new_fallback_domain_agreement(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def rank_fallback_domain_agreement(item: FallbackDomainAgreement) -> float:
    return pending_steward_profile_weight(6, True)


def summarize_weighted_glossary_term_proposals_for_agreement(
    items: list[WeightedGlossaryTermProposal],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_fallback_domain_agreements_from_proposal(
    items: list[WeightedGlossaryTermProposal],
) -> list[FallbackDomainAgreement]:
    out: list[FallbackDomainAgreement] = []
    for item in items:
        derived = new_fallback_domain_agreement(item.code + "-copy", item.label())
        out.append(derived)
    return out


def project_fallback_domain_agreement(item: FallbackDomainAgreement) -> str:
    return normalize_tiered_glossary_term_quota_code(item.code)
