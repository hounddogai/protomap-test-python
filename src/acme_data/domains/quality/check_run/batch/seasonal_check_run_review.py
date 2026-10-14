"""Seasonal check run reviews: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.review.incident_policy import IncidentPolicy
from acme_data.domains.quality.incident.review.incident_record import classify_incident_record
from acme_data.domains.quality.quarantine.template.quarantine_policy import QuarantinePolicy
from acme_data.domains.quality.quarantine.template.quarantine_template import quarantine_template_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SeasonalCheckRunReviewStatus(StrEnum):
    """Where a seasonal check run review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalCheckRunReview:
    """A seasonal check run review as the check run team keeps it."""

    code: str
    label: str
    summary: str
    null_ratio: float
    maximum: float
    name: str
    grace_days: int
    watermark: int
    job_id: str
    owner_team: str
    status: SeasonalCheckRunReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalCheckRunReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalCheckRunReviewStatus) -> bool:
        match self.status:
            case SeasonalCheckRunReviewStatus.CREATED:
                return next_ == SeasonalCheckRunReviewStatus.VALIDATED
            case SeasonalCheckRunReviewStatus.VALIDATED:
                match next_:
                    case SeasonalCheckRunReviewStatus.PUBLISHED:
                        return True
                return False
            case SeasonalCheckRunReviewStatus.PUBLISHED:
                match next_:
                    case SeasonalCheckRunReviewStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalCheckRunReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal check run review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_total(self) -> float:
        return round(float(self.watermark) - float(self.grace_days), 2)

    def copy(self) -> SeasonalCheckRunReview:
        return SeasonalCheckRunReview(
            code=self.code,
            label=self.label,
            summary=self.summary,
            null_ratio=self.null_ratio,
            maximum=self.maximum,
            name=self.name,
            grace_days=self.grace_days,
            watermark=self.watermark,
            job_id=self.job_id,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_seasonal_check_run_review(code: str, label: str) -> SeasonalCheckRunReview:
    """Starts a seasonal check run review in status created."""
    return SeasonalCheckRunReview(
        code=code,
        label=label,
        summary="",
        null_ratio=0.0,
        maximum=0.0,
        name="",
        grace_days=0,
        watermark=0,
        job_id="",
        owner_team="",
        status=SeasonalCheckRunReviewStatus.CREATED,
    )


class SeasonalCheckRunReviewStore(Protocol):
    """Keeps seasonal check run reviews by code."""

    def find(self, code: str) -> SeasonalCheckRunReview | None: ...

    def save(self, item: SeasonalCheckRunReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalCheckRunReview]: ...


@dataclass
class MemorySeasonalCheckRunReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalCheckRunReview]
    order: list[str]

    def find(self, code: str) -> SeasonalCheckRunReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalCheckRunReview) -> None:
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

    def list(self) -> list[SeasonalCheckRunReview]:
        out: list[SeasonalCheckRunReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_check_run_review_store() -> SeasonalCheckRunReviewStore:
    return MemorySeasonalCheckRunReviewStore(items={}, order=[])


@dataclass
class CachedSeasonalCheckRunReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalCheckRunReviewStore
    entries: dict[str, SeasonalCheckRunReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalCheckRunReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalCheckRunReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalCheckRunReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalCheckRunReview]:
        return self.inner.list()


def new_cached_seasonal_check_run_review_store(
    inner: MemorySeasonalCheckRunReviewStore,
    ttl: int,
    clock: Clock,
) -> SeasonalCheckRunReviewStore:
    return CachedSeasonalCheckRunReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalCheckRunReviewQuery:
    """Selects seasonal check run reviews. Empty fields match all."""

    owner_team: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalCheckRunReview) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalCheckRunReview]) -> list[SeasonalCheckRunReview]:
        matched: list[SeasonalCheckRunReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_check_run_reviews(
    store: SeasonalCheckRunReviewStore,
    query: SeasonalCheckRunReviewQuery,
) -> list[SeasonalCheckRunReview]:
    return query.apply(store.list())


class SeasonalCheckRunReviewStep(Protocol):
    """One step of the seasonal check run review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalCheckRunReview, value: float) -> float: ...


@dataclass
class FlaggedSeasonalCheckRunReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalCheckRunReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalCheckRunReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalCheckRunReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentSeasonalCheckRunReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalCheckRunReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalCheckRunReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalCheckRunReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalCheckRunReviewWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: SeasonalCheckRunReview, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class SeasonalCheckRunReviewEngine:
    """Runs the seasonal check run review steps in order and keeps a trace of each."""

    steps: list[SeasonalCheckRunReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalCheckRunReview) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[SeasonalCheckRunReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_check_run_review_engine(flags: Registry) -> SeasonalCheckRunReviewEngine:
    return SeasonalCheckRunReviewEngine(
        steps=[FlaggedSeasonalCheckRunReviewAdjuster(flags=flags, flag="seasonal-check-run-review-lenient", percent=-8.8), RoundingSeasonalCheckRunReviewAdjuster(step=0.5), PercentSeasonalCheckRunReviewAdjuster(percent=7.3), TieredSeasonalCheckRunReviewAdjuster(bounds=[3425.0, 4802.0, 8690.0], rates=[0.99, 0.85, 0.85]), SeasonalCheckRunReviewWatermarkOffsetAdjuster(weight=0.85)],
        trace=[],
        floor=4.5,
        ceiling=24353.5,
    )


@dataclass
class SeasonalCheckRunReviewView:
    """How screens and exports show a seasonal check run review."""

    code_text: str
    label_text: str
    summary: str
    null_ratio: str
    maximum_text: str
    name: str
    grace_days: str
    watermark: str
    job_id_text: str
    owner_team: str
    status_label: str


def to_seasonal_check_run_review_view(item: SeasonalCheckRunReview) -> SeasonalCheckRunReviewView:
    return SeasonalCheckRunReviewView(
        code_text=truncate(item.code, 120),
        label_text=item.label,
        summary=truncate(item.summary, 64),
        null_ratio=format(item.null_ratio, ".2f"),
        maximum_text=format(item.maximum, ".2f"),
        name=truncate(item.name, 80),
        grace_days=str(item.grace_days),
        watermark=str(item.watermark),
        job_id_text=truncate(item.job_id, 120),
        owner_team=truncate(item.owner_team, 80),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_check_run_review_views(items: list[SeasonalCheckRunReview]) -> list[SeasonalCheckRunReviewView]:
    views: list[SeasonalCheckRunReviewView] = []
    for item in items:
        views.append(to_seasonal_check_run_review_view(item))
    return views


def sum_seasonal_check_run_review_view(view: SeasonalCheckRunReviewView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_maximum = float(view.maximum_text)
    parsed_grace_days = int(view.grace_days)
    return parsed_null_ratio + parsed_maximum + float(parsed_grace_days)


def probe_seasonal_check_run_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-check-run-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_check_run_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57003.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57003.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_quarantine_policies_for_review(items: list[QuarantinePolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_seasonal_check_run_reviews_from_policy(items: list[QuarantinePolicy]) -> list[SeasonalCheckRunReview]:
    out: list[SeasonalCheckRunReview] = []
    for item in items:
        derived = new_seasonal_check_run_review(item.code + "-plan", item.label())
        out.append(derived)
    return out


def normalize_seasonal_check_run_review(item: SeasonalCheckRunReview) -> str:
    return quarantine_template_bucket(item.weighted_total())


def summarize_incident_policies_for_review(items: list[IncidentPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_seasonal_check_run_reviews_from_policy_extra(
    items: list[IncidentPolicy],
) -> list[SeasonalCheckRunReview]:
    out: list[SeasonalCheckRunReview] = []
    for item in items:
        derived = new_seasonal_check_run_review(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_seasonal_check_run_review(item: SeasonalCheckRunReview) -> str:
    return classify_incident_record(item.weighted_total())
