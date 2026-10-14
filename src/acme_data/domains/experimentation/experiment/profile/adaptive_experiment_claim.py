"""Adaptive experiment claims: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.tier.global_guardrail_notice import GlobalGuardrailNotice
from acme_data.domains.experimentation.guardrail.tier.seasonal_guardrail_reservation import (
    seasonal_guardrail_reservation_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveExperimentClaimStatus(StrEnum):
    """Where a adaptive experiment claim is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveExperimentClaim:
    """A adaptive experiment claim as the experiment team keeps it."""

    code: str
    title: str
    ceiling: float
    budget: float
    ends_at: int
    description: str
    visible: bool
    currency: str
    revision: int
    status: AdaptiveExperimentClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExperimentClaimStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExperimentClaimStatus) -> bool:
        match self.status:
            case AdaptiveExperimentClaimStatus.NEW:
                match next_:
                    case AdaptiveExperimentClaimStatus.QUEUED:
                        return True
                return False
            case AdaptiveExperimentClaimStatus.QUEUED:
                match next_:
                    case AdaptiveExperimentClaimStatus.RUNNING | AdaptiveExperimentClaimStatus.DONE:
                        return True
                return False
            case AdaptiveExperimentClaimStatus.RUNNING:
                match next_:
                    case AdaptiveExperimentClaimStatus.DONE | AdaptiveExperimentClaimStatus.FAILED:
                        return True
                return False
            case AdaptiveExperimentClaimStatus.DONE:
                match next_:
                    case AdaptiveExperimentClaimStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveExperimentClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive experiment claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_exposure(self) -> float:
        return round(self.budget - self.ceiling, 2)

    def copy(self) -> AdaptiveExperimentClaim:
        return AdaptiveExperimentClaim(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            budget=self.budget,
            ends_at=self.ends_at,
            description=self.description,
            visible=self.visible,
            currency=self.currency,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_experiment_claim(code: str, title: str) -> AdaptiveExperimentClaim:
    """Starts a adaptive experiment claim in status new."""
    return AdaptiveExperimentClaim(
        code=code,
        title=title,
        ceiling=0.0,
        budget=0.0,
        ends_at=0,
        description="",
        visible=False,
        currency="",
        revision=0,
        status=AdaptiveExperimentClaimStatus.NEW,
    )


class AdaptiveExperimentClaimRule(Protocol):
    """A rule a adaptive experiment claim must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveExperimentClaim) -> list[str]: ...


@dataclass
class AdaptiveExperimentClaimTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveExperimentClaim) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExperimentClaimRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveExperimentClaim) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExperimentClaimCeilingRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveExperimentClaim) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveExperimentClaimValidator:
    """Runs every rule of a adaptive experiment claim."""

    rules: list[AdaptiveExperimentClaimRule]

    def validate(self, item: AdaptiveExperimentClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveExperimentClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveExperimentClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_experiment_claim_validator() -> AdaptiveExperimentClaimValidator:
    return AdaptiveExperimentClaimValidator(
        rules=[AdaptiveExperimentClaimTitleLengthRule(max_length=64), AdaptiveExperimentClaimRequiredTitleRule(message="adaptive experiment claim needs a value"), AdaptiveExperimentClaimCeilingRangeRule(min=6.8, max=4057.5)],
    )


class AdaptiveExperimentClaimStore(Protocol):
    """Keeps adaptive experiment claims by code."""

    def find(self, code: str) -> AdaptiveExperimentClaim | None: ...

    def save(self, item: AdaptiveExperimentClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveExperimentClaim]: ...


@dataclass
class MemoryAdaptiveExperimentClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveExperimentClaim]
    order: list[str]

    def find(self, code: str) -> AdaptiveExperimentClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveExperimentClaim) -> None:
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

    def list(self) -> list[AdaptiveExperimentClaim]:
        out: list[AdaptiveExperimentClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_experiment_claim_store() -> AdaptiveExperimentClaimStore:
    return MemoryAdaptiveExperimentClaimStore(items={}, order=[])


@dataclass
class CachedAdaptiveExperimentClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveExperimentClaimStore
    entries: dict[str, AdaptiveExperimentClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveExperimentClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveExperimentClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveExperimentClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveExperimentClaim]:
        return self.inner.list()


def new_cached_adaptive_experiment_claim_store(
    inner: MemoryAdaptiveExperimentClaimStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveExperimentClaimStore:
    return CachedAdaptiveExperimentClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveExperimentClaimQuery:
    """Selects adaptive experiment claims. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveExperimentClaim) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveExperimentClaim]) -> list[AdaptiveExperimentClaim]:
        matched: list[AdaptiveExperimentClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_experiment_claims(
    store: AdaptiveExperimentClaimStore,
    query: AdaptiveExperimentClaimQuery,
) -> list[AdaptiveExperimentClaim]:
    return query.apply(store.list())


@dataclass
class AdaptiveExperimentClaimView:
    """How screens and exports show a adaptive experiment claim."""

    code: str
    title: str
    ceiling: str
    budget_text: str
    ends_at: str
    description_text: str
    visible: str
    currency: str
    revision: str
    status_label: str


def to_adaptive_experiment_claim_view(item: AdaptiveExperimentClaim) -> AdaptiveExperimentClaimView:
    return AdaptiveExperimentClaimView(
        code=truncate(item.code, 64),
        title=truncate(item.title, 80),
        ceiling=format(item.ceiling, ".2f"),
        budget_text=format(item.budget, ".2f"),
        ends_at=str(item.ends_at),
        description_text=item.description,
        visible=f"{item.visible}",
        currency=truncate(item.currency, 80),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_experiment_claim_views(items: list[AdaptiveExperimentClaim]) -> list[AdaptiveExperimentClaimView]:
    views: list[AdaptiveExperimentClaimView] = []
    for item in items:
        views.append(to_adaptive_experiment_claim_view(item))
    return views


def sum_adaptive_experiment_claim_view(view: AdaptiveExperimentClaimView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_budget = float(view.budget_text)
    parsed_ends_at = int(view.ends_at)
    return parsed_ceiling + parsed_budget + float(parsed_ends_at)


@dataclass
class AdaptiveExperimentClaimReport:
    """Totals of adaptive experiment claims by title."""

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


def build_adaptive_experiment_claim_report(
    title: str,
    items: list[AdaptiveExperimentClaim],
    clock: Clock,
) -> AdaptiveExperimentClaimReport:
    groups: dict[str, list[AdaptiveExperimentClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveExperimentClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return AdaptiveExperimentClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_experiment_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def adaptive_experiment_claim_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_adaptive_experiment_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-experiment-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_experiment_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_global_guardrail_notices_for_claim(items: list[GlobalGuardrailNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_adaptive_experiment_claims_from_notice(
    items: list[GlobalGuardrailNotice],
) -> list[AdaptiveExperimentClaim]:
    out: list[AdaptiveExperimentClaim] = []
    for item in items:
        derived = new_adaptive_experiment_claim(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_adaptive_experiment_claim(item: AdaptiveExperimentClaim) -> str:
    return seasonal_guardrail_reservation_bucket(item.weighted_exposure())
