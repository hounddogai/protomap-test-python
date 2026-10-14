"""Adaptive domain agreements: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.certification_rollup.adaptive_certification_budget import (
    adaptive_certification_budget_bucket,
)
from acme_data.domains.catalogops.certification.certification_rollup.scheduled_certification_rollup import (
    ScheduledCertificationRollup,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class AdaptiveDomainAgreementStatus(StrEnum):
    """Where a adaptive domain agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveDomainAgreement:
    """A adaptive domain agreement. Its code is unique within a tenant."""

    code: str
    name: str
    row_count: int
    attempts: int
    ends_at: int
    version: int
    status: AdaptiveDomainAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveDomainAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveDomainAgreementStatus) -> bool:
        match self.status:
            case AdaptiveDomainAgreementStatus.NEW:
                return next_ == AdaptiveDomainAgreementStatus.QUEUED or next_ == AdaptiveDomainAgreementStatus.RUNNING
            case AdaptiveDomainAgreementStatus.QUEUED:
                return next_ == AdaptiveDomainAgreementStatus.RUNNING or next_ == AdaptiveDomainAgreementStatus.DONE
            case AdaptiveDomainAgreementStatus.RUNNING:
                match next_:
                    case AdaptiveDomainAgreementStatus.DONE:
                        return True
                return False
            case AdaptiveDomainAgreementStatus.DONE:
                return next_ == AdaptiveDomainAgreementStatus.FAILED
        return False

    def move_to(self, next_: AdaptiveDomainAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive domain agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'adaptive domain agreement'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.attempts) - float(self.version), 2)

    def copy(self) -> AdaptiveDomainAgreement:
        return AdaptiveDomainAgreement(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            attempts=self.attempts,
            ends_at=self.ends_at,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_domain_agreement(code: str, name: str) -> AdaptiveDomainAgreement:
    """Starts a adaptive domain agreement in status new."""
    return AdaptiveDomainAgreement(
        code=code,
        name=name,
        row_count=0,
        attempts=0,
        ends_at=0,
        version=0,
        status=AdaptiveDomainAgreementStatus.NEW,
    )


class AdaptiveDomainAgreementRule(Protocol):
    """A rule a adaptive domain agreement must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveDomainAgreement) -> list[str]: ...


@dataclass
class AdaptiveDomainAgreementRequiredNameRule:
    message: str

    def check(self, item: AdaptiveDomainAgreement) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDomainAgreementNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveDomainAgreement) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDomainAgreementRowCountRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveDomainAgreement) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveDomainAgreementVersionRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveDomainAgreement) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveDomainAgreementAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveDomainAgreement) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveDomainAgreementValidator:
    """Runs every rule of a adaptive domain agreement."""

    rules: list[AdaptiveDomainAgreementRule]

    def validate(self, item: AdaptiveDomainAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveDomainAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveDomainAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_domain_agreement_validator() -> AdaptiveDomainAgreementValidator:
    return AdaptiveDomainAgreementValidator(
        rules=[AdaptiveDomainAgreementRequiredNameRule(message="adaptive domain agreement needs this field"), AdaptiveDomainAgreementNameLengthRule(max_length=16), AdaptiveDomainAgreementRowCountRangeRule(min=80, max=255), AdaptiveDomainAgreementVersionRangeRule(min=120, max=1000), AdaptiveDomainAgreementAttemptsRangeRule(min=120, max=3600)],
    )


class AdaptiveDomainAgreementStore(Protocol):
    """Keeps adaptive domain agreements by code."""

    def find(self, code: str) -> AdaptiveDomainAgreement | None: ...

    def save(self, item: AdaptiveDomainAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveDomainAgreement]: ...


@dataclass
class MemoryAdaptiveDomainAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveDomainAgreement]
    order: list[str]

    def find(self, code: str) -> AdaptiveDomainAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveDomainAgreement) -> None:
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

    def list(self) -> list[AdaptiveDomainAgreement]:
        out: list[AdaptiveDomainAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_domain_agreement_store() -> AdaptiveDomainAgreementStore:
    return MemoryAdaptiveDomainAgreementStore(items={}, order=[])


@dataclass
class CachedAdaptiveDomainAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveDomainAgreementStore
    entries: dict[str, AdaptiveDomainAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveDomainAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveDomainAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveDomainAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveDomainAgreement]:
        return self.inner.list()


def new_cached_adaptive_domain_agreement_store(
    inner: MemoryAdaptiveDomainAgreementStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveDomainAgreementStore:
    return CachedAdaptiveDomainAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveDomainAgreementQuery:
    """Selects adaptive domain agreements. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveDomainAgreement) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveDomainAgreement]) -> list[AdaptiveDomainAgreement]:
        matched: list[AdaptiveDomainAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_domain_agreements(
    store: AdaptiveDomainAgreementStore,
    query: AdaptiveDomainAgreementQuery,
) -> list[AdaptiveDomainAgreement]:
    return query.apply(store.list())


class AdaptiveDomainAgreementAdjuster(Protocol):
    """One step of the adaptive domain agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveDomainAgreement, value: float) -> float: ...


@dataclass
class MinimumAdaptiveDomainAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveDomainAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAdaptiveDomainAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveDomainAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveDomainAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveDomainAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveDomainAgreementEngine:
    """Runs the adaptive domain agreement steps in order and keeps a trace of each."""

    steps: list[AdaptiveDomainAgreementAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveDomainAgreement) -> float:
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

    def evaluate_all(self, items: list[AdaptiveDomainAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_domain_agreement_engine() -> AdaptiveDomainAgreementEngine:
    return AdaptiveDomainAgreementEngine(
        steps=[MinimumAdaptiveDomainAgreementAdjuster(minimum=13.4), PercentAdaptiveDomainAgreementAdjuster(percent=20.2), CapAdaptiveDomainAgreementAdjuster(cap=38025.0)],
        trace=[],
        floor=1.0,
        ceiling=87145.1,
    )


@dataclass
class AdaptiveDomainAgreementView:
    """How screens and exports show a adaptive domain agreement."""

    code: str
    name: str
    row_count_text: str
    attempts: str
    ends_at: str
    version: str
    status_label: str


def to_adaptive_domain_agreement_view(item: AdaptiveDomainAgreement) -> AdaptiveDomainAgreementView:
    return AdaptiveDomainAgreementView(
        code=item.code,
        name=item.name,
        row_count_text=str(item.row_count),
        attempts=str(item.attempts),
        ends_at=str(item.ends_at),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_domain_agreement_views(items: list[AdaptiveDomainAgreement]) -> list[AdaptiveDomainAgreementView]:
    views: list[AdaptiveDomainAgreementView] = []
    for item in items:
        views.append(to_adaptive_domain_agreement_view(item))
    return views


def sum_adaptive_domain_agreement_view(view: AdaptiveDomainAgreementView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_attempts = int(view.attempts)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_row_count) + float(parsed_attempts) + float(parsed_ends_at)


@dataclass
class AdaptiveDomainAgreementManager:
    """Moves adaptive domain agreements through their life cycle and keeps a journal of what it did."""

    store: AdaptiveDomainAgreementStore
    validator: AdaptiveDomainAgreementValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveDomainAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive domain agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveDomainAgreementStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive domain agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveDomainAgreementStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive domain agreement {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_domain_agreement_manager(
    store: AdaptiveDomainAgreementStore,
    clock: Clock,
) -> AdaptiveDomainAgreementManager:
    return AdaptiveDomainAgreementManager(
        store=store,
        validator=default_adaptive_domain_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_domain_agreement_engine(),
    )


def normalize_adaptive_domain_agreement_code(code: str) -> str:
    """Puts a adaptive domain agreement code in its canonical ADA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ADA-"):
        return clean
    return f"ADA-{clean.replace(' ', '-')}"


def merge_adaptive_domain_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_scheduled_certification_rollups_for_agreement(
    items: list[ScheduledCertificationRollup],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_adaptive_domain_agreements_from_rollup(
    items: list[ScheduledCertificationRollup],
) -> list[AdaptiveDomainAgreement]:
    out: list[AdaptiveDomainAgreement] = []
    for item in items:
        derived = new_adaptive_domain_agreement(item.code + "-copy", item.label())
        out.append(derived)
    return out


def summarize_adaptive_domain_agreement(item: AdaptiveDomainAgreement) -> str:
    return adaptive_certification_budget_bucket(item.net_value())
