"""Adaptive deployment ledgers: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.review.training_run_review import (
    TrainingRunReview,
    normalize_training_run_review_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveDeploymentLedgerStatus(StrEnum):
    """Where a adaptive deployment ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveDeploymentLedger:
    """The record of a adaptive deployment ledger and its current status."""

    code: str
    label: str
    unit: str
    timezone: str
    drift: float
    revision: int
    margin: float
    attempts: int
    priority: int
    phone: str
    summary: str
    status: AdaptiveDeploymentLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveDeploymentLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveDeploymentLedgerStatus) -> bool:
        match self.status:
            case AdaptiveDeploymentLedgerStatus.DRAFT:
                return next_ == AdaptiveDeploymentLedgerStatus.CLOSED
            case AdaptiveDeploymentLedgerStatus.PENDING:
                match next_:
                    case AdaptiveDeploymentLedgerStatus.SUSPENDED:
                        return True
                return False
            case AdaptiveDeploymentLedgerStatus.ACTIVE:
                match next_:
                    case AdaptiveDeploymentLedgerStatus.CLOSED:
                        return True
                return False
            case AdaptiveDeploymentLedgerStatus.SUSPENDED:
                match next_:
                    case AdaptiveDeploymentLedgerStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveDeploymentLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive deployment ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_volume(self) -> float:
        return round(float(self.revision) - float(self.attempts), 2)

    def copy(self) -> AdaptiveDeploymentLedger:
        return AdaptiveDeploymentLedger(
            code=self.code,
            label=self.label,
            unit=self.unit,
            timezone=self.timezone,
            drift=self.drift,
            revision=self.revision,
            margin=self.margin,
            attempts=self.attempts,
            priority=self.priority,
            phone=self.phone,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_adaptive_deployment_ledger(code: str, label: str) -> AdaptiveDeploymentLedger:
    """Starts a adaptive deployment ledger in status draft."""
    return AdaptiveDeploymentLedger(
        code=code,
        label=label,
        unit="",
        timezone="",
        drift=0.0,
        revision=0,
        margin=0.0,
        attempts=0,
        priority=0,
        phone="",
        summary="",
        status=AdaptiveDeploymentLedgerStatus.DRAFT,
    )


class AdaptiveDeploymentLedgerRule(Protocol):
    """A rule a adaptive deployment ledger must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveDeploymentLedger) -> list[str]: ...


@dataclass
class AdaptiveDeploymentLedgerMarginRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveDeploymentLedger) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveDeploymentLedgerDriftRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveDeploymentLedger) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveDeploymentLedgerTimezoneLengthRule:
    max_length: int

    def check(self, item: AdaptiveDeploymentLedger) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDeploymentLedgerRequiredTimezoneRule:
    message: str

    def check(self, item: AdaptiveDeploymentLedger) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDeploymentLedgerAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveDeploymentLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class AdaptiveDeploymentLedgerValidator:
    """Runs every rule of a adaptive deployment ledger."""

    rules: list[AdaptiveDeploymentLedgerRule]

    def validate(self, item: AdaptiveDeploymentLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveDeploymentLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveDeploymentLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_deployment_ledger_validator() -> AdaptiveDeploymentLedgerValidator:
    return AdaptiveDeploymentLedgerValidator(
        rules=[AdaptiveDeploymentLedgerMarginRangeRule(min=3.7, max=2142.9), AdaptiveDeploymentLedgerDriftRangeRule(min=0.6, max=4301.6), AdaptiveDeploymentLedgerTimezoneLengthRule(max_length=86400), AdaptiveDeploymentLedgerRequiredTimezoneRule(message="adaptive deployment ledger needs this field"), AdaptiveDeploymentLedgerAllowedCodeRule(allowed=["strict"])],
    )


class AdaptiveDeploymentLedgerStore(Protocol):
    """Keeps adaptive deployment ledgers by code."""

    def find(self, code: str) -> AdaptiveDeploymentLedger | None: ...

    def save(self, item: AdaptiveDeploymentLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveDeploymentLedger]: ...


@dataclass
class MemoryAdaptiveDeploymentLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveDeploymentLedger]
    order: list[str]

    def find(self, code: str) -> AdaptiveDeploymentLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveDeploymentLedger) -> None:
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

    def list(self) -> list[AdaptiveDeploymentLedger]:
        out: list[AdaptiveDeploymentLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_deployment_ledger_store() -> AdaptiveDeploymentLedgerStore:
    return MemoryAdaptiveDeploymentLedgerStore(items={}, order=[])


@dataclass
class CachedAdaptiveDeploymentLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveDeploymentLedgerStore
    entries: dict[str, AdaptiveDeploymentLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveDeploymentLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveDeploymentLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveDeploymentLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveDeploymentLedger]:
        return self.inner.list()


def new_cached_adaptive_deployment_ledger_store(
    inner: MemoryAdaptiveDeploymentLedgerStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveDeploymentLedgerStore:
    return CachedAdaptiveDeploymentLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveDeploymentLedgerQuery:
    """Selects adaptive deployment ledgers. Empty fields match all."""

    unit: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveDeploymentLedger) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveDeploymentLedger]) -> list[AdaptiveDeploymentLedger]:
        matched: list[AdaptiveDeploymentLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_deployment_ledgers(
    store: AdaptiveDeploymentLedgerStore,
    query: AdaptiveDeploymentLedgerQuery,
) -> list[AdaptiveDeploymentLedger]:
    return query.apply(store.list())


@dataclass
class AdaptiveDeploymentLedgerView:
    """How screens and exports show a adaptive deployment ledger."""

    code: str
    label: str
    unit_text: str
    timezone: str
    drift: str
    revision: str
    margin_text: str
    attempts: str
    priority: str
    phone_text: str
    summary: str
    status_label: str


def to_adaptive_deployment_ledger_view(item: AdaptiveDeploymentLedger) -> AdaptiveDeploymentLedgerView:
    return AdaptiveDeploymentLedgerView(
        code=item.code,
        label=truncate(item.label, 80),
        unit_text=item.unit,
        timezone=item.timezone,
        drift=format(item.drift, ".2f"),
        revision=str(item.revision),
        margin_text=format(item.margin, ".2f"),
        attempts=str(item.attempts),
        priority=str(item.priority),
        phone_text=item.phone,
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_deployment_ledger_views(
    items: list[AdaptiveDeploymentLedger],
) -> list[AdaptiveDeploymentLedgerView]:
    views: list[AdaptiveDeploymentLedgerView] = []
    for item in items:
        views.append(to_adaptive_deployment_ledger_view(item))
    return views


def sum_adaptive_deployment_ledger_view(view: AdaptiveDeploymentLedgerView) -> float:
    parsed_drift = float(view.drift)
    parsed_revision = int(view.revision)
    parsed_margin = float(view.margin_text)
    return parsed_drift + float(parsed_revision) + parsed_margin


def adaptive_deployment_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32741.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32741.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_adaptive_deployment_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_adaptive_deployment_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-deployment-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_training_run_reviews_for_ledger(items: list[TrainingRunReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_adaptive_deployment_ledgers_from_review(
    items: list[TrainingRunReview],
) -> list[AdaptiveDeploymentLedger]:
    out: list[AdaptiveDeploymentLedger] = []
    for item in items:
        derived = new_adaptive_deployment_ledger(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_adaptive_deployment_ledger(item: AdaptiveDeploymentLedger) -> str:
    return normalize_training_run_review_code(item.code)
