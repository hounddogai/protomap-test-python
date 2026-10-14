"""Mapping reviews: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MappingReviewStatus(StrEnum):
    """Where a mapping review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MappingReview:
    """One mapping review, with what the planners need to act on it."""

    code: str
    title: str
    channel: str
    starts_at: int
    description: str
    external_ref: str
    dataset_id: str
    ratio: float
    drift: float
    attributes: dict[str, str]
    reviewer: str
    status: MappingReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MappingReviewStatus) -> bool:
        match self.status:
            case MappingReviewStatus.DRAFT:
                match next_:
                    case MappingReviewStatus.CLOSED:
                        return True
                return False
            case MappingReviewStatus.PENDING:
                return next_ == MappingReviewStatus.ACTIVE
            case MappingReviewStatus.ACTIVE:
                return next_ == MappingReviewStatus.CLOSED
            case MappingReviewStatus.SUSPENDED:
                match next_:
                    case MappingReviewStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: MappingReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'mapping review'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_value(self) -> float:
        return round(float(self.starts_at) * self.drift, 2)

    def copy(self) -> MappingReview:
        return MappingReview(
            code=self.code,
            title=self.title,
            channel=self.channel,
            starts_at=self.starts_at,
            description=self.description,
            external_ref=self.external_ref,
            dataset_id=self.dataset_id,
            ratio=self.ratio,
            drift=self.drift,
            attributes=self.attributes,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_mapping_review(code: str, title: str) -> MappingReview:
    """Starts a mapping review in status draft."""
    return MappingReview(
        code=code,
        title=title,
        channel="",
        starts_at=0,
        description="",
        external_ref="",
        dataset_id="",
        ratio=0.0,
        drift=0.0,
        attributes={},
        reviewer="",
        status=MappingReviewStatus.DRAFT,
    )


class MappingReviewRule(Protocol):
    """A rule a mapping review must pass. Check returns its problems, or none."""

    def check(self, item: MappingReview) -> list[str]: ...


@dataclass
class MappingReviewCodeLengthRule:
    max_length: int

    def check(self, item: MappingReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingReviewStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: MappingReview) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MappingReviewRequiredTitleRule:
    message: str

    def check(self, item: MappingReview) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingReviewValidator:
    """Runs every rule of a mapping review."""

    rules: list[MappingReviewRule]

    def validate(self, item: MappingReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MappingReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_review_validator() -> MappingReviewValidator:
    return MappingReviewValidator(
        rules=[MappingReviewCodeLengthRule(max_length=16), MappingReviewStartsAtRangeRule(min=1000, max=86400), MappingReviewRequiredTitleRule(message="mapping review needs a value")],
    )


class MappingReviewStore(Protocol):
    """Keeps mapping reviews by code."""

    def find(self, code: str) -> MappingReview | None: ...

    def save(self, item: MappingReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingReview]: ...


@dataclass
class MemoryMappingReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingReview]
    order: list[str]

    def find(self, code: str) -> MappingReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingReview) -> None:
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

    def list(self) -> list[MappingReview]:
        out: list[MappingReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_review_store() -> MappingReviewStore:
    return MemoryMappingReviewStore(items={}, order=[])


@dataclass
class CachedMappingReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingReviewStore
    entries: dict[str, MappingReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingReview]:
        return self.inner.list()


def new_cached_mapping_review_store(inner: MemoryMappingReviewStore, ttl: int, clock: Clock) -> MappingReviewStore:
    return CachedMappingReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingReviewQuery:
    """Selects mapping reviews. Empty fields match all."""

    channel: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: MappingReview) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingReview]) -> list[MappingReview]:
        matched: list[MappingReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_reviews(store: MappingReviewStore, query: MappingReviewQuery) -> list[MappingReview]:
    return query.apply(store.list())


class MappingReviewStep(Protocol):
    """One step of the mapping review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingReview, value: float) -> float: ...


@dataclass
class MinimumMappingReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MappingReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredMappingReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MappingReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingMappingReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MappingReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MappingReviewDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: MappingReview, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class FlaggedMappingReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MappingReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelMappingReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: MappingReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MappingReviewEngine:
    """Runs the mapping review steps in order and keeps a trace of each."""

    steps: list[MappingReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MappingReview) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MappingReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_mapping_review_engine(flags: Registry) -> MappingReviewEngine:
    return MappingReviewEngine(
        steps=[MinimumMappingReviewAdjuster(minimum=36.3), TieredMappingReviewAdjuster(bounds=[5898.0, 7971.0, 8648.0], rates=[1.09, 0.84, 1.0]), RoundingMappingReviewAdjuster(step=5.0), MappingReviewDriftOffsetAdjuster(weight=1.01), FlaggedMappingReviewAdjuster(flags=flags, flag="mapping-review-strict", percent=1.5), ChannelMappingReviewAdjuster(factors={"west": 0.94, "south": 0.77, "online": 1.31})],
        trace=[],
        floor=3.8,
        ceiling=58997.7,
    )


@dataclass
class MappingReviewView:
    """How screens and exports show a mapping review."""

    code: str
    title: str
    channel: str
    starts_at: str
    description: str
    external_ref_text: str
    dataset_id: str
    ratio_text: str
    drift_text: str
    reviewer: str
    status_label: str


def to_mapping_review_view(item: MappingReview) -> MappingReviewView:
    return MappingReviewView(
        code=item.code,
        title=item.title,
        channel=item.channel,
        starts_at=str(item.starts_at),
        description=item.description,
        external_ref_text=item.external_ref,
        dataset_id=truncate(item.dataset_id, 120),
        ratio_text=format(item.ratio, ".2f"),
        drift_text=format(item.drift, ".2f"),
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_mapping_review_views(items: list[MappingReview]) -> list[MappingReviewView]:
    views: list[MappingReviewView] = []
    for item in items:
        views.append(to_mapping_review_view(item))
    return views


def sum_mapping_review_view(view: MappingReviewView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_ratio = float(view.ratio_text)
    parsed_drift = float(view.drift_text)
    return float(parsed_starts_at) + parsed_ratio + parsed_drift


@dataclass
class MappingReviewReport:
    """Totals of mapping reviews by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_mapping_review_report(title: str, items: list[MappingReview], clock: Clock) -> MappingReviewReport:
    groups: dict[str, list[MappingReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MappingReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return MappingReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MappingReviewCoordinator:
    """Moves mapping reviews through their life cycle and keeps a journal of what it did."""

    store: MappingReviewStore
    validator: MappingReviewValidator
    clock: Clock
    journal: list[str]
    engine: MappingReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping review {code} not found")
        self.validator.require_valid(item)
        item.move_to(MappingReviewStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MappingReviewStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping review {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_mapping_review_coordinator(
    store: MappingReviewStore,
    clock: Clock,
    flags: Registry,
) -> MappingReviewCoordinator:
    return MappingReviewCoordinator(
        store=store,
        validator=default_mapping_review_validator(),
        clock=clock,
        journal=[],
        engine=default_mapping_review_engine(flags),
    )


def probe_mapping_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("mapping-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_mapping_review(score: float) -> str:
    """Names the band a mapping review score falls in."""
    if score < 41.1:
        return "low"
    if score < 51.5:
        return "medium"
    return "minimal"
