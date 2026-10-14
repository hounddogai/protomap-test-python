"""Scheduled evaluation quotas: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledEvaluationQuotaStatus(StrEnum):
    """Where a scheduled evaluation quota is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledEvaluationQuota:
    """A scheduled evaluation quota as the evaluation team keeps it."""

    code: str
    title: str
    attributes: dict[str, str]
    archived: bool
    null_ratio: float
    rate: float
    revision: int
    ceiling: float
    status: ScheduledEvaluationQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledEvaluationQuotaStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledEvaluationQuotaStatus) -> bool:
        match self.status:
            case ScheduledEvaluationQuotaStatus.OPEN:
                return next_ == ScheduledEvaluationQuotaStatus.RESOLVED or next_ == ScheduledEvaluationQuotaStatus.REOPENED
            case ScheduledEvaluationQuotaStatus.IN_REVIEW:
                match next_:
                    case ScheduledEvaluationQuotaStatus.REOPENED:
                        return True
                return False
            case ScheduledEvaluationQuotaStatus.RESOLVED:
                return next_ == ScheduledEvaluationQuotaStatus.ARCHIVED
            case ScheduledEvaluationQuotaStatus.REOPENED:
                match next_:
                    case ScheduledEvaluationQuotaStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledEvaluationQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled evaluation quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(float(self.revision) * self.null_ratio, 2)

    def copy(self) -> ScheduledEvaluationQuota:
        return ScheduledEvaluationQuota(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            archived=self.archived,
            null_ratio=self.null_ratio,
            rate=self.rate,
            revision=self.revision,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_evaluation_quota(code: str, title: str) -> ScheduledEvaluationQuota:
    """Starts a scheduled evaluation quota in status open."""
    return ScheduledEvaluationQuota(
        code=code,
        title=title,
        attributes={},
        archived=False,
        null_ratio=0.0,
        rate=0.0,
        revision=0,
        ceiling=0.0,
        status=ScheduledEvaluationQuotaStatus.OPEN,
    )


class ScheduledEvaluationQuotaStore(Protocol):
    """Keeps scheduled evaluation quotas by code."""

    def find(self, code: str) -> ScheduledEvaluationQuota | None: ...

    def save(self, item: ScheduledEvaluationQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledEvaluationQuota]: ...


@dataclass
class MemoryScheduledEvaluationQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledEvaluationQuota]
    order: list[str]

    def find(self, code: str) -> ScheduledEvaluationQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledEvaluationQuota) -> None:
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

    def list(self) -> list[ScheduledEvaluationQuota]:
        out: list[ScheduledEvaluationQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_evaluation_quota_store() -> ScheduledEvaluationQuotaStore:
    return MemoryScheduledEvaluationQuotaStore(items={}, order=[])


@dataclass
class CachedScheduledEvaluationQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledEvaluationQuotaStore
    entries: dict[str, ScheduledEvaluationQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledEvaluationQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledEvaluationQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledEvaluationQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledEvaluationQuota]:
        return self.inner.list()


def new_cached_scheduled_evaluation_quota_store(
    inner: MemoryScheduledEvaluationQuotaStore,
    ttl: int,
    clock: Clock,
) -> ScheduledEvaluationQuotaStore:
    return CachedScheduledEvaluationQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledEvaluationQuotaQuery:
    """Selects scheduled evaluation quotas. Empty fields match all."""

    title: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledEvaluationQuota) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledEvaluationQuota]) -> list[ScheduledEvaluationQuota]:
        matched: list[ScheduledEvaluationQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_evaluation_quotas(
    store: ScheduledEvaluationQuotaStore,
    query: ScheduledEvaluationQuotaQuery,
) -> list[ScheduledEvaluationQuota]:
    return query.apply(store.list())


class ScheduledEvaluationQuotaModifier(Protocol):
    """One step of the scheduled evaluation quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledEvaluationQuota, value: float) -> float: ...


@dataclass
class TitleScheduledEvaluationQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ScheduledEvaluationQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredScheduledEvaluationQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledEvaluationQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentScheduledEvaluationQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledEvaluationQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledEvaluationQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledEvaluationQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledEvaluationQuotaEngine:
    """Runs the scheduled evaluation quota steps in order and keeps a trace of each."""

    steps: list[ScheduledEvaluationQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledEvaluationQuota) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[ScheduledEvaluationQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_evaluation_quota_engine() -> ScheduledEvaluationQuotaEngine:
    return ScheduledEvaluationQuotaEngine(
        steps=[TitleScheduledEvaluationQuotaAdjuster(factors={"online": 1.1, "west": 0.95}), TieredScheduledEvaluationQuotaAdjuster(bounds=[328.0, 2368.0, 3206.0, 6194.0], rates=[1.11, 1.13, 1.05, 0.85]), PercentScheduledEvaluationQuotaAdjuster(percent=-3.8), RoundingScheduledEvaluationQuotaAdjuster(step=0.05)],
        trace=[],
        floor=3.5,
        ceiling=59960.7,
    )


@dataclass
class ScheduledEvaluationQuotaReport:
    """Totals of scheduled evaluation quotas by title."""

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


def build_scheduled_evaluation_quota_report(
    title: str,
    items: list[ScheduledEvaluationQuota],
    clock: Clock,
) -> ScheduledEvaluationQuotaReport:
    groups: dict[str, list[ScheduledEvaluationQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledEvaluationQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return ScheduledEvaluationQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_scheduled_evaluation_quota(score: float) -> str:
    """Names the band a scheduled evaluation quota score falls in."""
    if score < 14.0:
        return "critical"
    if score < 53.3:
        return "high"
    if score < 88.3:
        return "ok"
    return "minimal"


def normalize_scheduled_evaluation_quota_code(code: str) -> str:
    """Puts a scheduled evaluation quota code in its canonical SEQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SEQ-"):
        return clean
    return f"SEQ-{clean.replace(' ', '-')}"


def scheduled_evaluation_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 35566.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 35566.0:
            break
        spent += amount
        accepted += 1
    return accepted
