"""Seasonal deployment claims: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalDeploymentClaimStatus(StrEnum):
    """Where a seasonal deployment claim is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalDeploymentClaim:
    """A seasonal deployment claim. Its code is unique within a tenant."""

    code: str
    name: str
    category: str
    retries: int
    batch_size: int
    approved: bool
    notes: str
    dataset_id: str
    ends_at: int
    status: SeasonalDeploymentClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalDeploymentClaimStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalDeploymentClaimStatus) -> bool:
        match self.status:
            case SeasonalDeploymentClaimStatus.PROPOSED:
                match next_:
                    case SeasonalDeploymentClaimStatus.APPROVED | SeasonalDeploymentClaimStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalDeploymentClaimStatus.APPROVED:
                return next_ == SeasonalDeploymentClaimStatus.REJECTED or next_ == SeasonalDeploymentClaimStatus.WITHDRAWN
            case SeasonalDeploymentClaimStatus.REJECTED:
                return next_ == SeasonalDeploymentClaimStatus.WITHDRAWN
        return False

    def move_to(self, next_: SeasonalDeploymentClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal deployment claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_load(self) -> float:
        return round(float(self.batch_size) - float(self.retries), 2)

    def copy(self) -> SeasonalDeploymentClaim:
        return SeasonalDeploymentClaim(
            code=self.code,
            name=self.name,
            category=self.category,
            retries=self.retries,
            batch_size=self.batch_size,
            approved=self.approved,
            notes=self.notes,
            dataset_id=self.dataset_id,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_seasonal_deployment_claim(code: str, name: str) -> SeasonalDeploymentClaim:
    """Starts a seasonal deployment claim in status proposed."""
    return SeasonalDeploymentClaim(
        code=code,
        name=name,
        category="",
        retries=0,
        batch_size=0,
        approved=False,
        notes="",
        dataset_id="",
        ends_at=0,
        status=SeasonalDeploymentClaimStatus.PROPOSED,
    )


class SeasonalDeploymentClaimRule(Protocol):
    """A rule a seasonal deployment claim must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalDeploymentClaim) -> list[str]: ...


@dataclass
class SeasonalDeploymentClaimCategoryLengthRule:
    max_length: int

    def check(self, item: SeasonalDeploymentClaim) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalDeploymentClaimEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalDeploymentClaim) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class SeasonalDeploymentClaimAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalDeploymentClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class SeasonalDeploymentClaimValidator:
    """Runs every rule of a seasonal deployment claim."""

    rules: list[SeasonalDeploymentClaimRule]

    def validate(self, item: SeasonalDeploymentClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalDeploymentClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalDeploymentClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_deployment_claim_validator() -> SeasonalDeploymentClaimValidator:
    return SeasonalDeploymentClaimValidator(
        rules=[SeasonalDeploymentClaimCategoryLengthRule(max_length=80), SeasonalDeploymentClaimEndsAtRangeRule(min=1000, max=86400), SeasonalDeploymentClaimAllowedCodeRule(allowed=["lenient", "adaptive"])],
    )


class SeasonalDeploymentClaimStore(Protocol):
    """Keeps seasonal deployment claims by code."""

    def find(self, code: str) -> SeasonalDeploymentClaim | None: ...

    def save(self, item: SeasonalDeploymentClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalDeploymentClaim]: ...


@dataclass
class MemorySeasonalDeploymentClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalDeploymentClaim]
    order: list[str]

    def find(self, code: str) -> SeasonalDeploymentClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalDeploymentClaim) -> None:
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

    def list(self) -> list[SeasonalDeploymentClaim]:
        out: list[SeasonalDeploymentClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_deployment_claim_store() -> SeasonalDeploymentClaimStore:
    return MemorySeasonalDeploymentClaimStore(items={}, order=[])


@dataclass
class CachedSeasonalDeploymentClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalDeploymentClaimStore
    entries: dict[str, SeasonalDeploymentClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalDeploymentClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalDeploymentClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalDeploymentClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalDeploymentClaim]:
        return self.inner.list()


def new_cached_seasonal_deployment_claim_store(
    inner: MemorySeasonalDeploymentClaimStore,
    ttl: int,
    clock: Clock,
) -> SeasonalDeploymentClaimStore:
    return CachedSeasonalDeploymentClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalDeploymentClaimQuery:
    """Selects seasonal deployment claims. Empty fields match all."""

    category: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalDeploymentClaim) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalDeploymentClaim]) -> list[SeasonalDeploymentClaim]:
        matched: list[SeasonalDeploymentClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_deployment_claims(
    store: SeasonalDeploymentClaimStore,
    query: SeasonalDeploymentClaimQuery,
) -> list[SeasonalDeploymentClaim]:
    return query.apply(store.list())


class SeasonalDeploymentClaimAdjuster(Protocol):
    """One step of the seasonal deployment claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalDeploymentClaim, value: float) -> float: ...


@dataclass
class TieredSeasonalDeploymentClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalDeploymentClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategorySeasonalDeploymentClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: SeasonalDeploymentClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalDeploymentClaimEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: SeasonalDeploymentClaim, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class SeasonalDeploymentClaimEngine:
    """Runs the seasonal deployment claim steps in order and keeps a trace of each."""

    steps: list[SeasonalDeploymentClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalDeploymentClaim) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[SeasonalDeploymentClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_deployment_claim_engine() -> SeasonalDeploymentClaimEngine:
    return SeasonalDeploymentClaimEngine(
        steps=[TieredSeasonalDeploymentClaimAdjuster(bounds=[1286.0, 5193.0, 5534.0, 5973.0], rates=[0.93, 1.2, 1.04, 1.16]), CategorySeasonalDeploymentClaimAdjuster(factors={"south": 0.91, "online": 1.3}), SeasonalDeploymentClaimEndsAtOffsetAdjuster(weight=0.59)],
        trace=[],
        floor=2.0,
        ceiling=6606.0,
    )


@dataclass
class SeasonalDeploymentClaimReport:
    """Totals of seasonal deployment claims by category."""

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


def build_seasonal_deployment_claim_report(
    title: str,
    items: list[SeasonalDeploymentClaim],
    clock: Clock,
) -> SeasonalDeploymentClaimReport:
    groups: dict[str, list[SeasonalDeploymentClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalDeploymentClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return SeasonalDeploymentClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_deployment_claim_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def seasonal_deployment_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def merge_seasonal_deployment_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_deployment_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83231.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83231.0:
            break
        spent += amount
        accepted += 1
    return accepted
