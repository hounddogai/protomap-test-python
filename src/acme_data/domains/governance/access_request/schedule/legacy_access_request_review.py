"""Legacy access request reviews: the record, its stores, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.metric.purpose_draft import purpose_draft_bucket
from acme_data.domains.governance.purpose.metric.purpose_metric import PurposeMetric
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyAccessRequestReviewStatus(StrEnum):
    """Where a legacy access request review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyAccessRequestReview:
    """A legacy access request review. Its code is unique within a tenant."""

    code: str
    name: str
    discount: float
    tags: list[str]
    timezone: str
    budget: float
    contact_email: str
    status: LegacyAccessRequestReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyAccessRequestReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyAccessRequestReviewStatus) -> bool:
        match self.status:
            case LegacyAccessRequestReviewStatus.CREATED:
                return next_ == LegacyAccessRequestReviewStatus.VALIDATED or next_ == LegacyAccessRequestReviewStatus.PUBLISHED
            case LegacyAccessRequestReviewStatus.VALIDATED:
                return next_ == LegacyAccessRequestReviewStatus.RETIRED
            case LegacyAccessRequestReviewStatus.PUBLISHED:
                match next_:
                    case LegacyAccessRequestReviewStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyAccessRequestReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy access request review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy access request review'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_volume(self) -> float:
        return round(self.budget * self.discount, 2)

    def copy(self) -> LegacyAccessRequestReview:
        return LegacyAccessRequestReview(
            code=self.code,
            name=self.name,
            discount=self.discount,
            tags=self.tags,
            timezone=self.timezone,
            budget=self.budget,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_access_request_review(code: str, name: str) -> LegacyAccessRequestReview:
    """Starts a legacy access request review in status created."""
    return LegacyAccessRequestReview(
        code=code,
        name=name,
        discount=0.0,
        tags=[],
        timezone="",
        budget=0.0,
        contact_email="",
        status=LegacyAccessRequestReviewStatus.CREATED,
    )


class LegacyAccessRequestReviewStore(Protocol):
    """Keeps legacy access request reviews by code."""

    def find(self, code: str) -> LegacyAccessRequestReview | None: ...

    def save(self, item: LegacyAccessRequestReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyAccessRequestReview]: ...


@dataclass
class MemoryLegacyAccessRequestReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyAccessRequestReview]
    order: list[str]

    def find(self, code: str) -> LegacyAccessRequestReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyAccessRequestReview) -> None:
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

    def list(self) -> list[LegacyAccessRequestReview]:
        out: list[LegacyAccessRequestReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_access_request_review_store() -> LegacyAccessRequestReviewStore:
    return MemoryLegacyAccessRequestReviewStore(items={}, order=[])


@dataclass
class CachedLegacyAccessRequestReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyAccessRequestReviewStore
    entries: dict[str, LegacyAccessRequestReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyAccessRequestReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyAccessRequestReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyAccessRequestReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyAccessRequestReview]:
        return self.inner.list()


def new_cached_legacy_access_request_review_store(
    inner: MemoryLegacyAccessRequestReviewStore,
    ttl: int,
    clock: Clock,
) -> LegacyAccessRequestReviewStore:
    return CachedLegacyAccessRequestReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyAccessRequestReviewQuery:
    """Selects legacy access request reviews. Empty fields match all."""

    name: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyAccessRequestReview) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyAccessRequestReview]) -> list[LegacyAccessRequestReview]:
        matched: list[LegacyAccessRequestReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_access_request_reviews(
    store: LegacyAccessRequestReviewStore,
    query: LegacyAccessRequestReviewQuery,
) -> list[LegacyAccessRequestReview]:
    return query.apply(store.list())


class LegacyAccessRequestReviewAdjuster(Protocol):
    """One step of the legacy access request review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyAccessRequestReview, value: float) -> float: ...


@dataclass
class RoundingLegacyAccessRequestReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyAccessRequestReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentLegacyAccessRequestReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyAccessRequestReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyAccessRequestReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyAccessRequestReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameLegacyAccessRequestReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LegacyAccessRequestReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyAccessRequestReviewEngine:
    """Runs the legacy access request review steps in order and keeps a trace of each."""

    steps: list[LegacyAccessRequestReviewAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyAccessRequestReview) -> float:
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

    def evaluate_all(self, items: list[LegacyAccessRequestReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_access_request_review_engine() -> LegacyAccessRequestReviewEngine:
    return LegacyAccessRequestReviewEngine(
        steps=[RoundingLegacyAccessRequestReviewAdjuster(step=0.1), PercentLegacyAccessRequestReviewAdjuster(percent=15.9), TieredLegacyAccessRequestReviewAdjuster(bounds=[3112.0, 5591.0, 8822.0, 9802.0], rates=[0.83, 1.11, 1.09, 0.87]), NameLegacyAccessRequestReviewAdjuster(factors={"east": 1.26})],
        trace=[],
        floor=3.4,
        ceiling=98823.1,
    )


@dataclass
class LegacyAccessRequestReviewReport:
    """Totals of legacy access request reviews by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_legacy_access_request_review_report(
    title: str,
    items: list[LegacyAccessRequestReview],
    clock: Clock,
) -> LegacyAccessRequestReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return LegacyAccessRequestReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_access_request_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66586.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66586.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_legacy_access_request_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-access-request-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_purpose_metrics_for_review(items: list[PurposeMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_legacy_access_request_reviews_from_metric(items: list[PurposeMetric]) -> list[LegacyAccessRequestReview]:
    out: list[LegacyAccessRequestReview] = []
    for item in items:
        derived = new_legacy_access_request_review(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_legacy_access_request_review(item: LegacyAccessRequestReview) -> str:
    return purpose_draft_bucket(item.projected_volume())
