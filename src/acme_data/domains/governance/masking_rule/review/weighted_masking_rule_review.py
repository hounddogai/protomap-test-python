"""Weighted masking rule reviews: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.notice.purpose_plan import PurposePlan
from acme_data.domains.governance.purpose.notice.purpose_proposal import classify_purpose_proposal
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class WeightedMaskingRuleReviewStatus(StrEnum):
    """Where a weighted masking rule review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedMaskingRuleReview:
    """A weighted masking rule review as the masking rule team keeps it."""

    code: str
    name: str
    phone: str
    region: str
    threshold: float
    channel: str
    limit: int
    status: WeightedMaskingRuleReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedMaskingRuleReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedMaskingRuleReviewStatus) -> bool:
        match self.status:
            case WeightedMaskingRuleReviewStatus.IDLE:
                match next_:
                    case WeightedMaskingRuleReviewStatus.WARMING | WeightedMaskingRuleReviewStatus.READY:
                        return True
                return False
            case WeightedMaskingRuleReviewStatus.WARMING:
                return next_ == WeightedMaskingRuleReviewStatus.READY
            case WeightedMaskingRuleReviewStatus.READY:
                match next_:
                    case WeightedMaskingRuleReviewStatus.DRAINING | WeightedMaskingRuleReviewStatus.STOPPED:
                        return True
                return False
            case WeightedMaskingRuleReviewStatus.DRAINING:
                return next_ == WeightedMaskingRuleReviewStatus.STOPPED
        return False

    def move_to(self, next_: WeightedMaskingRuleReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted masking rule review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted masking rule review'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.limit) - self.threshold, 2)

    def copy(self) -> WeightedMaskingRuleReview:
        return WeightedMaskingRuleReview(
            code=self.code,
            name=self.name,
            phone=self.phone,
            region=self.region,
            threshold=self.threshold,
            channel=self.channel,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_weighted_masking_rule_review(code: str, name: str) -> WeightedMaskingRuleReview:
    """Starts a weighted masking rule review in status idle."""
    return WeightedMaskingRuleReview(
        code=code,
        name=name,
        phone="",
        region="",
        threshold=0.0,
        channel="",
        limit=0,
        status=WeightedMaskingRuleReviewStatus.IDLE,
    )


class WeightedMaskingRuleReviewStore(Protocol):
    """Keeps weighted masking rule reviews by code."""

    def find(self, code: str) -> WeightedMaskingRuleReview | None: ...

    def save(self, item: WeightedMaskingRuleReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedMaskingRuleReview]: ...


@dataclass
class MemoryWeightedMaskingRuleReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedMaskingRuleReview]
    order: list[str]

    def find(self, code: str) -> WeightedMaskingRuleReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedMaskingRuleReview) -> None:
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

    def list(self) -> list[WeightedMaskingRuleReview]:
        out: list[WeightedMaskingRuleReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_masking_rule_review_store() -> WeightedMaskingRuleReviewStore:
    return MemoryWeightedMaskingRuleReviewStore(items={}, order=[])


@dataclass
class CachedWeightedMaskingRuleReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedMaskingRuleReviewStore
    entries: dict[str, WeightedMaskingRuleReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedMaskingRuleReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedMaskingRuleReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedMaskingRuleReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedMaskingRuleReview]:
        return self.inner.list()


def new_cached_weighted_masking_rule_review_store(
    inner: MemoryWeightedMaskingRuleReviewStore,
    ttl: int,
    clock: Clock,
) -> WeightedMaskingRuleReviewStore:
    return CachedWeightedMaskingRuleReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedMaskingRuleReviewQuery:
    """Selects weighted masking rule reviews. Empty fields match all."""

    region: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedMaskingRuleReview) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedMaskingRuleReview]) -> list[WeightedMaskingRuleReview]:
        matched: list[WeightedMaskingRuleReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_masking_rule_reviews(
    store: WeightedMaskingRuleReviewStore,
    query: WeightedMaskingRuleReviewQuery,
) -> list[WeightedMaskingRuleReview]:
    return query.apply(store.list())


class WeightedMaskingRuleReviewStep(Protocol):
    """One step of the weighted masking rule review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedMaskingRuleReview, value: float) -> float: ...


@dataclass
class PercentWeightedMaskingRuleReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedMaskingRuleReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionWeightedMaskingRuleReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: WeightedMaskingRuleReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingWeightedMaskingRuleReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedMaskingRuleReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumWeightedMaskingRuleReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedMaskingRuleReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredWeightedMaskingRuleReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedMaskingRuleReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedMaskingRuleReviewEngine:
    """Runs the weighted masking rule review steps in order and keeps a trace of each."""

    steps: list[WeightedMaskingRuleReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedMaskingRuleReview) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[WeightedMaskingRuleReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_masking_rule_review_engine() -> WeightedMaskingRuleReviewEngine:
    return WeightedMaskingRuleReviewEngine(
        steps=[PercentWeightedMaskingRuleReviewAdjuster(percent=-7.6), RegionWeightedMaskingRuleReviewAdjuster(factors={"online": 1.13, "retail": 0.91}), RoundingWeightedMaskingRuleReviewAdjuster(step=0.5), MinimumWeightedMaskingRuleReviewAdjuster(minimum=33.0), TieredWeightedMaskingRuleReviewAdjuster(bounds=[3921.0, 5705.0], rates=[1.07, 1.05])],
        trace=[],
        floor=4.9,
        ceiling=3449.0,
    )


@dataclass
class WeightedMaskingRuleReviewView:
    """How screens and exports show a weighted masking rule review."""

    code: str
    name: str
    phone: str
    region: str
    threshold: str
    channel: str
    limit: str
    status_label: str


def to_weighted_masking_rule_review_view(item: WeightedMaskingRuleReview) -> WeightedMaskingRuleReviewView:
    return WeightedMaskingRuleReviewView(
        code=truncate(item.code, 64),
        name=item.name,
        phone=item.phone,
        region=truncate(item.region, 64),
        threshold=format(item.threshold, ".2f"),
        channel=truncate(item.channel, 64),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_masking_rule_review_views(
    items: list[WeightedMaskingRuleReview],
) -> list[WeightedMaskingRuleReviewView]:
    views: list[WeightedMaskingRuleReviewView] = []
    for item in items:
        views.append(to_weighted_masking_rule_review_view(item))
    return views


def sum_weighted_masking_rule_review_view(view: WeightedMaskingRuleReviewView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_limit = int(view.limit)
    return parsed_threshold + float(parsed_limit)


def weighted_masking_rule_review_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_weighted_masking_rule_review(score: float) -> str:
    """Names the band a weighted masking rule review score falls in."""
    if score < 21.7:
        return "watch"
    if score < 23.4:
        return "medium"
    return "critical"


def normalize_weighted_masking_rule_review_code(code: str) -> str:
    """Puts a weighted masking rule review code in its canonical WMRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WMRR-"):
        return clean
    return f"WMRR-{clean.replace(' ', '-')}"


def summarize_purpose_plans_for_review(items: list[PurposePlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_weighted_masking_rule_reviews_from_plan(items: list[PurposePlan]) -> list[WeightedMaskingRuleReview]:
    out: list[WeightedMaskingRuleReview] = []
    for item in items:
        derived = new_weighted_masking_rule_review(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def settle_weighted_masking_rule_review(item: WeightedMaskingRuleReview) -> str:
    return classify_purpose_proposal(item.adjusted_load())
