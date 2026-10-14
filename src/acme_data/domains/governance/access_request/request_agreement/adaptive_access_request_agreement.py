"""Adaptive access request agreements: the record, its validation rules, stores, calculation, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.consent_request.manual_consent_agreement import (
    normalize_manual_consent_agreement_code,
)
from acme_data.domains.governance.consent.consent_request.scheduled_consent_adjustment import (
    ScheduledConsentAdjustment,
)
from acme_data.domains.governance.masking_rule.rule_snapshot.adaptive_masking_rule_manifest import (
    AdaptiveMaskingRuleManifest,
)
from acme_data.domains.governance.masking_rule.rule_snapshot.weighted_masking_rule_batch import (
    classify_weighted_masking_rule_batch,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveAccessRequestAgreementStatus(StrEnum):
    """Where a adaptive access request agreement is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveAccessRequestAgreement:
    """One adaptive access request agreement, with what the planners need to act on it."""

    code: str
    title: str
    category: str
    schema_version: int
    source: str
    budget: float
    status: AdaptiveAccessRequestAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveAccessRequestAgreementStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveAccessRequestAgreementStatus) -> bool:
        match self.status:
            case AdaptiveAccessRequestAgreementStatus.PLANNED:
                match next_:
                    case AdaptiveAccessRequestAgreementStatus.SCHEDULED | AdaptiveAccessRequestAgreementStatus.IN_PROGRESS:
                        return True
                return False
            case AdaptiveAccessRequestAgreementStatus.SCHEDULED:
                return next_ == AdaptiveAccessRequestAgreementStatus.CANCELLED
            case AdaptiveAccessRequestAgreementStatus.IN_PROGRESS:
                return next_ == AdaptiveAccessRequestAgreementStatus.COMPLETED or next_ == AdaptiveAccessRequestAgreementStatus.CANCELLED
            case AdaptiveAccessRequestAgreementStatus.COMPLETED:
                match next_:
                    case AdaptiveAccessRequestAgreementStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveAccessRequestAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive access request agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'adaptive access request agreement'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.schema_version) - self.budget, 2)

    def copy(self) -> AdaptiveAccessRequestAgreement:
        return AdaptiveAccessRequestAgreement(
            code=self.code,
            title=self.title,
            category=self.category,
            schema_version=self.schema_version,
            source=self.source,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_adaptive_access_request_agreement(code: str, title: str) -> AdaptiveAccessRequestAgreement:
    """Starts a adaptive access request agreement in status planned."""
    return AdaptiveAccessRequestAgreement(
        code=code,
        title=title,
        category="",
        schema_version=0,
        source="",
        budget=0.0,
        status=AdaptiveAccessRequestAgreementStatus.PLANNED,
    )


class AdaptiveAccessRequestAgreementRule(Protocol):
    """A rule a adaptive access request agreement must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveAccessRequestAgreement) -> list[str]: ...


@dataclass
class AdaptiveAccessRequestAgreementRequiredSourceRule:
    message: str

    def check(self, item: AdaptiveAccessRequestAgreement) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveAccessRequestAgreementRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveAccessRequestAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveAccessRequestAgreementSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveAccessRequestAgreement) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveAccessRequestAgreementAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveAccessRequestAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class AdaptiveAccessRequestAgreementValidator:
    """Runs every rule of a adaptive access request agreement."""

    rules: list[AdaptiveAccessRequestAgreementRule]

    def validate(self, item: AdaptiveAccessRequestAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveAccessRequestAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveAccessRequestAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_access_request_agreement_validator() -> AdaptiveAccessRequestAgreementValidator:
    return AdaptiveAccessRequestAgreementValidator(
        rules=[AdaptiveAccessRequestAgreementRequiredSourceRule(message="adaptive access request agreement needs a value"), AdaptiveAccessRequestAgreementRequiredCodeRule(message="adaptive access request agreement needs an entry"), AdaptiveAccessRequestAgreementSchemaVersionRangeRule(min=32, max=32), AdaptiveAccessRequestAgreementAllowedCodeRule(allowed=["pending"])],
    )


class AdaptiveAccessRequestAgreementStore(Protocol):
    """Keeps adaptive access request agreements by code."""

    def find(self, code: str) -> AdaptiveAccessRequestAgreement | None: ...

    def save(self, item: AdaptiveAccessRequestAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveAccessRequestAgreement]: ...


@dataclass
class MemoryAdaptiveAccessRequestAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveAccessRequestAgreement]
    order: list[str]

    def find(self, code: str) -> AdaptiveAccessRequestAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveAccessRequestAgreement) -> None:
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

    def list(self) -> list[AdaptiveAccessRequestAgreement]:
        out: list[AdaptiveAccessRequestAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_access_request_agreement_store() -> AdaptiveAccessRequestAgreementStore:
    return MemoryAdaptiveAccessRequestAgreementStore(items={}, order=[])


@dataclass
class CachedAdaptiveAccessRequestAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveAccessRequestAgreementStore
    entries: dict[str, AdaptiveAccessRequestAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveAccessRequestAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveAccessRequestAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveAccessRequestAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveAccessRequestAgreement]:
        return self.inner.list()


def new_cached_adaptive_access_request_agreement_store(
    inner: MemoryAdaptiveAccessRequestAgreementStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveAccessRequestAgreementStore:
    return CachedAdaptiveAccessRequestAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveAccessRequestAgreementQuery:
    """Selects adaptive access request agreements. Empty fields match all."""

    category: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveAccessRequestAgreement) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveAccessRequestAgreement]) -> list[AdaptiveAccessRequestAgreement]:
        matched: list[AdaptiveAccessRequestAgreement] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_access_request_agreements(
    store: AdaptiveAccessRequestAgreementStore,
    query: AdaptiveAccessRequestAgreementQuery,
) -> list[AdaptiveAccessRequestAgreement]:
    return query.apply(store.list())


class AdaptiveAccessRequestAgreementModifier(Protocol):
    """One step of the adaptive access request agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveAccessRequestAgreement, value: float) -> float: ...


@dataclass
class CategoryAdaptiveAccessRequestAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: AdaptiveAccessRequestAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentAdaptiveAccessRequestAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveAccessRequestAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveAccessRequestAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveAccessRequestAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveAccessRequestAgreementEngine:
    """Runs the adaptive access request agreement steps in order and keeps a trace of each."""

    steps: list[AdaptiveAccessRequestAgreementModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveAccessRequestAgreement) -> float:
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

    def evaluate_all(self, items: list[AdaptiveAccessRequestAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_access_request_agreement_engine() -> AdaptiveAccessRequestAgreementEngine:
    return AdaptiveAccessRequestAgreementEngine(
        steps=[CategoryAdaptiveAccessRequestAgreementAdjuster(factors={"central": 1.0}), PercentAdaptiveAccessRequestAgreementAdjuster(percent=-18.8), RoundingAdaptiveAccessRequestAgreementAdjuster(step=0.05)],
        trace=[],
        floor=3.3,
        ceiling=50404.1,
    )


@dataclass
class AdaptiveAccessRequestAgreementReport:
    """Totals of adaptive access request agreements by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_adaptive_access_request_agreement_report(
    title: str,
    items: list[AdaptiveAccessRequestAgreement],
    clock: Clock,
) -> AdaptiveAccessRequestAgreementReport:
    groups: dict[str, list[AdaptiveAccessRequestAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveAccessRequestAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return AdaptiveAccessRequestAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveAccessRequestAgreementService:
    """Moves adaptive access request agreements through their life cycle and keeps a journal of what it did."""

    store: AdaptiveAccessRequestAgreementStore
    validator: AdaptiveAccessRequestAgreementValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveAccessRequestAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive access request agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveAccessRequestAgreementStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive access request agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveAccessRequestAgreementStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive access request agreement {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_adaptive_access_request_agreement_service(
    store: AdaptiveAccessRequestAgreementStore,
    clock: Clock,
) -> AdaptiveAccessRequestAgreementService:
    return AdaptiveAccessRequestAgreementService(
        store=store,
        validator=default_adaptive_access_request_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_access_request_agreement_engine(),
    )


def adaptive_access_request_agreement_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_adaptive_access_request_agreement(score: float) -> str:
    """Names the band a adaptive access request agreement score falls in."""
    if score < 15.3:
        return "critical"
    if score < 16.9:
        return "ok"
    if score < 53.9:
        return "minimal"
    if score < 72.4:
        return "medium"
    return "high"


def adaptive_access_request_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def summarize_adaptive_masking_rule_manifests_for_agreement(
    items: list[AdaptiveMaskingRuleManifest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_adaptive_access_request_agreements_from_manifest(
    items: list[AdaptiveMaskingRuleManifest],
) -> list[AdaptiveAccessRequestAgreement]:
    out: list[AdaptiveAccessRequestAgreement] = []
    for item in items:
        derived = new_adaptive_access_request_agreement(item.code + "-next", item.label())
        out.append(derived)
    return out


def classify_adaptive_access_request_agreement_extra(item: AdaptiveAccessRequestAgreement) -> str:
    return classify_weighted_masking_rule_batch(item.net_value())


def summarize_scheduled_consent_adjustments_for_agreement(
    items: list[ScheduledConsentAdjustment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_adaptive_access_request_agreements_from_adjustment(
    items: list[ScheduledConsentAdjustment],
) -> list[AdaptiveAccessRequestAgreement]:
    out: list[AdaptiveAccessRequestAgreement] = []
    for item in items:
        derived = new_adaptive_access_request_agreement(item.code + "-plan", item.label())
        out.append(derived)
    return out


def normalize_adaptive_access_request_agreement(item: AdaptiveAccessRequestAgreement) -> str:
    return normalize_manual_consent_agreement_code(item.code)
