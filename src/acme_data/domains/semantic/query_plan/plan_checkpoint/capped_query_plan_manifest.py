"""Capped query plan manifests: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedQueryPlanManifestStatus(StrEnum):
    """Where a capped query plan manifest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedQueryPlanManifest:
    """The record of a capped query plan manifest and its current status."""

    code: str
    title: str
    grace_days: int
    rate: float
    phone: str
    description: str
    discount: float
    status: CappedQueryPlanManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedQueryPlanManifestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedQueryPlanManifestStatus) -> bool:
        match self.status:
            case CappedQueryPlanManifestStatus.IDLE:
                return next_ == CappedQueryPlanManifestStatus.READY or next_ == CappedQueryPlanManifestStatus.STOPPED
            case CappedQueryPlanManifestStatus.WARMING:
                match next_:
                    case CappedQueryPlanManifestStatus.READY | CappedQueryPlanManifestStatus.DRAINING:
                        return True
                return False
            case CappedQueryPlanManifestStatus.READY:
                return next_ == CappedQueryPlanManifestStatus.STOPPED
            case CappedQueryPlanManifestStatus.DRAINING:
                match next_:
                    case CappedQueryPlanManifestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedQueryPlanManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped query plan manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_volume(self) -> float:
        return round(self.discount + self.rate, 2)

    def copy(self) -> CappedQueryPlanManifest:
        return CappedQueryPlanManifest(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            rate=self.rate,
            phone=self.phone,
            description=self.description,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_query_plan_manifest(code: str, title: str) -> CappedQueryPlanManifest:
    """Starts a capped query plan manifest in status idle."""
    return CappedQueryPlanManifest(
        code=code,
        title=title,
        grace_days=0,
        rate=0.0,
        phone="",
        description="",
        discount=0.0,
        status=CappedQueryPlanManifestStatus.IDLE,
    )


class CappedQueryPlanManifestRule(Protocol):
    """A rule a capped query plan manifest must pass. Check returns its problems, or none."""

    def check(self, item: CappedQueryPlanManifest) -> list[str]: ...


@dataclass
class CappedQueryPlanManifestRequiredCodeRule:
    message: str

    def check(self, item: CappedQueryPlanManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedQueryPlanManifestTitleLengthRule:
    max_length: int

    def check(self, item: CappedQueryPlanManifest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedQueryPlanManifestDescriptionLengthRule:
    max_length: int

    def check(self, item: CappedQueryPlanManifest) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedQueryPlanManifestGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: CappedQueryPlanManifest) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class CappedQueryPlanManifestRateRangeRule:
    min: float
    max: float

    def check(self, item: CappedQueryPlanManifest) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class CappedQueryPlanManifestValidator:
    """Runs every rule of a capped query plan manifest."""

    rules: list[CappedQueryPlanManifestRule]

    def validate(self, item: CappedQueryPlanManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedQueryPlanManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedQueryPlanManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_query_plan_manifest_validator() -> CappedQueryPlanManifestValidator:
    return CappedQueryPlanManifestValidator(
        rules=[CappedQueryPlanManifestRequiredCodeRule(message="capped query plan manifest needs this field"), CappedQueryPlanManifestTitleLengthRule(max_length=86400), CappedQueryPlanManifestDescriptionLengthRule(max_length=120), CappedQueryPlanManifestGraceDaysRangeRule(min=32, max=1000), CappedQueryPlanManifestRateRangeRule(min=3.1, max=3511.0)],
    )


class CappedQueryPlanManifestStore(Protocol):
    """Keeps capped query plan manifests by code."""

    def find(self, code: str) -> CappedQueryPlanManifest | None: ...

    def save(self, item: CappedQueryPlanManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedQueryPlanManifest]: ...


@dataclass
class MemoryCappedQueryPlanManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedQueryPlanManifest]
    order: list[str]

    def find(self, code: str) -> CappedQueryPlanManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedQueryPlanManifest) -> None:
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

    def list(self) -> list[CappedQueryPlanManifest]:
        out: list[CappedQueryPlanManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_query_plan_manifest_store() -> CappedQueryPlanManifestStore:
    return MemoryCappedQueryPlanManifestStore(items={}, order=[])


@dataclass
class CachedCappedQueryPlanManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedQueryPlanManifestStore
    entries: dict[str, CappedQueryPlanManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedQueryPlanManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedQueryPlanManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedQueryPlanManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedQueryPlanManifest]:
        return self.inner.list()


def new_cached_capped_query_plan_manifest_store(
    inner: MemoryCappedQueryPlanManifestStore,
    ttl: int,
    clock: Clock,
) -> CappedQueryPlanManifestStore:
    return CachedCappedQueryPlanManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedQueryPlanManifestQuery:
    """Selects capped query plan manifests. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedQueryPlanManifest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedQueryPlanManifest]) -> list[CappedQueryPlanManifest]:
        matched: list[CappedQueryPlanManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_query_plan_manifests(
    store: CappedQueryPlanManifestStore,
    query: CappedQueryPlanManifestQuery,
) -> list[CappedQueryPlanManifest]:
    return query.apply(store.list())


@dataclass
class CappedQueryPlanManifestReport:
    """Totals of capped query plan manifests by title."""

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


def build_capped_query_plan_manifest_report(
    title: str,
    items: list[CappedQueryPlanManifest],
    clock: Clock,
) -> CappedQueryPlanManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return CappedQueryPlanManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_query_plan_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.23
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_capped_query_plan_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-query-plan-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
