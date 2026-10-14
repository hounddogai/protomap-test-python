"""Strict parameter estimates: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.parameter_adjustment.regional_parameter_score import (
    regional_parameter_score_weight,
)
from acme_data.domains.notebooks.parameter.parameter_adjustment.tiered_parameter_ledger import TieredParameterLedger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictParameterEstimateStatus(StrEnum):
    """Where a strict parameter estimate is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictParameterEstimate:
    """A strict parameter estimate. Its code is unique within a tenant."""

    code: str
    title: str
    attributes: dict[str, str]
    cost: float
    drift: float
    ends_at: int
    summary: str
    feature_name: str
    status: StrictParameterEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictParameterEstimateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictParameterEstimateStatus) -> bool:
        match self.status:
            case StrictParameterEstimateStatus.DRAFT:
                return next_ == StrictParameterEstimateStatus.SUSPENDED or next_ == StrictParameterEstimateStatus.CLOSED
            case StrictParameterEstimateStatus.PENDING:
                match next_:
                    case StrictParameterEstimateStatus.ACTIVE | StrictParameterEstimateStatus.SUSPENDED:
                        return True
                return False
            case StrictParameterEstimateStatus.ACTIVE:
                match next_:
                    case StrictParameterEstimateStatus.CLOSED:
                        return True
                return False
            case StrictParameterEstimateStatus.SUSPENDED:
                return next_ == StrictParameterEstimateStatus.CLOSED
        return False

    def move_to(self, next_: StrictParameterEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict parameter estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(self.cost * self.drift, 2)

    def copy(self) -> StrictParameterEstimate:
        return StrictParameterEstimate(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            cost=self.cost,
            drift=self.drift,
            ends_at=self.ends_at,
            summary=self.summary,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_parameter_estimate(code: str, title: str) -> StrictParameterEstimate:
    """Starts a strict parameter estimate in status draft."""
    return StrictParameterEstimate(
        code=code,
        title=title,
        attributes={},
        cost=0.0,
        drift=0.0,
        ends_at=0,
        summary="",
        feature_name="",
        status=StrictParameterEstimateStatus.DRAFT,
    )


class StrictParameterEstimateRule(Protocol):
    """A rule a strict parameter estimate must pass. Check returns its problems, or none."""

    def check(self, item: StrictParameterEstimate) -> list[str]: ...


@dataclass
class StrictParameterEstimateDriftRangeRule:
    min: float
    max: float

    def check(self, item: StrictParameterEstimate) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class StrictParameterEstimateCodePrefixRule:
    prefix: str

    def check(self, item: StrictParameterEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictParameterEstimateFeatureNameLengthRule:
    max_length: int

    def check(self, item: StrictParameterEstimate) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictParameterEstimateCodeLengthRule:
    max_length: int

    def check(self, item: StrictParameterEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictParameterEstimateAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: StrictParameterEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is duplicated"]
        return []


@dataclass
class StrictParameterEstimateRequiredTitleRule:
    message: str

    def check(self, item: StrictParameterEstimate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictParameterEstimateValidator:
    """Runs every rule of a strict parameter estimate."""

    rules: list[StrictParameterEstimateRule]

    def validate(self, item: StrictParameterEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictParameterEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictParameterEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_parameter_estimate_validator() -> StrictParameterEstimateValidator:
    return StrictParameterEstimateValidator(
        rules=[StrictParameterEstimateDriftRangeRule(min=6.6, max=3770.0), StrictParameterEstimateCodePrefixRule(prefix="OPS"), StrictParameterEstimateFeatureNameLengthRule(max_length=3600), StrictParameterEstimateCodeLengthRule(max_length=80), StrictParameterEstimateAllowedSummaryRule(allowed=["manual", "legacy", "legacy"]), StrictParameterEstimateRequiredTitleRule(message="strict parameter estimate needs this field")],
    )


class StrictParameterEstimateStore(Protocol):
    """Keeps strict parameter estimates by code."""

    def find(self, code: str) -> StrictParameterEstimate | None: ...

    def save(self, item: StrictParameterEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictParameterEstimate]: ...


@dataclass
class MemoryStrictParameterEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictParameterEstimate]
    order: list[str]

    def find(self, code: str) -> StrictParameterEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictParameterEstimate) -> None:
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

    def list(self) -> list[StrictParameterEstimate]:
        out: list[StrictParameterEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_parameter_estimate_store() -> StrictParameterEstimateStore:
    return MemoryStrictParameterEstimateStore(items={}, order=[])


@dataclass
class CachedStrictParameterEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictParameterEstimateStore
    entries: dict[str, StrictParameterEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictParameterEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictParameterEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictParameterEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictParameterEstimate]:
        return self.inner.list()


def new_cached_strict_parameter_estimate_store(
    inner: MemoryStrictParameterEstimateStore,
    ttl: int,
    clock: Clock,
) -> StrictParameterEstimateStore:
    return CachedStrictParameterEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictParameterEstimateQuery:
    """Selects strict parameter estimates. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictParameterEstimate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictParameterEstimate]) -> list[StrictParameterEstimate]:
        matched: list[StrictParameterEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_parameter_estimates(
    store: StrictParameterEstimateStore,
    query: StrictParameterEstimateQuery,
) -> list[StrictParameterEstimate]:
    return query.apply(store.list())


@dataclass
class StrictParameterEstimateView:
    """How screens and exports show a strict parameter estimate."""

    code: str
    title: str
    cost: str
    drift_text: str
    ends_at: str
    summary: str
    feature_name: str
    status_label: str


def to_strict_parameter_estimate_view(item: StrictParameterEstimate) -> StrictParameterEstimateView:
    return StrictParameterEstimateView(
        code=item.code,
        title=item.title,
        cost=format(item.cost, ".2f"),
        drift_text=format(item.drift, ".2f"),
        ends_at=str(item.ends_at),
        summary=item.summary,
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_strict_parameter_estimate_views(items: list[StrictParameterEstimate]) -> list[StrictParameterEstimateView]:
    views: list[StrictParameterEstimateView] = []
    for item in items:
        views.append(to_strict_parameter_estimate_view(item))
    return views


def sum_strict_parameter_estimate_view(view: StrictParameterEstimateView) -> float:
    parsed_cost = float(view.cost)
    parsed_drift = float(view.drift_text)
    parsed_ends_at = int(view.ends_at)
    return parsed_cost + parsed_drift + float(parsed_ends_at)


@dataclass
class StrictParameterEstimateReport:
    """Totals of strict parameter estimates by title."""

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


def build_strict_parameter_estimate_report(
    title: str,
    items: list[StrictParameterEstimate],
    clock: Clock,
) -> StrictParameterEstimateReport:
    groups: dict[str, list[StrictParameterEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictParameterEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return StrictParameterEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictParameterEstimateCoordinator:
    """Moves strict parameter estimates through their life cycle and keeps a journal of what it did."""

    store: StrictParameterEstimateStore
    validator: StrictParameterEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict parameter estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictParameterEstimateStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict parameter estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictParameterEstimateStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_strict_parameter_estimate_coordinator(
    store: StrictParameterEstimateStore,
    clock: Clock,
) -> StrictParameterEstimateCoordinator:
    return StrictParameterEstimateCoordinator(
        store=store,
        validator=default_strict_parameter_estimate_validator(),
        clock=clock,
        journal=[],
    )


def strict_parameter_estimate_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_strict_parameter_estimate_code(code: str) -> str:
    """Puts a strict parameter estimate code in its canonical SPE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SPE-"):
        return clean
    return f"SPE-{clean.replace(' ', '-')}"


def strict_parameter_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70404.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70404.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_tiered_parameter_ledgers_for_estimate(items: list[TieredParameterLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_strict_parameter_estimates_from_ledger(
    items: list[TieredParameterLedger],
) -> list[StrictParameterEstimate]:
    out: list[StrictParameterEstimate] = []
    for item in items:
        derived = new_strict_parameter_estimate(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_strict_parameter_estimate(item: StrictParameterEstimate) -> float:
    return regional_parameter_score_weight(2, True)
