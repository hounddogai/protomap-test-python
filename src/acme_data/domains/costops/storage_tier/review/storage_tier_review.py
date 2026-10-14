"""Storage tier reviews: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StorageTierReviewStatus(StrEnum):
    """Where a storage tier review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StorageTierReview:
    """A storage tier review. Its code is unique within a tenant."""

    code: str
    label: str
    source: str
    watermark: int
    created_at: int
    column: str
    drift: float
    cost: float
    duration_minutes: int
    region: str
    floor_value: float
    status: StorageTierReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StorageTierReviewStatus) -> bool:
        match self.status:
            case StorageTierReviewStatus.CREATED:
                return next_ == StorageTierReviewStatus.VALIDATED
            case StorageTierReviewStatus.VALIDATED:
                return next_ == StorageTierReviewStatus.PUBLISHED or next_ == StorageTierReviewStatus.RETIRED
            case StorageTierReviewStatus.PUBLISHED:
                match next_:
                    case StorageTierReviewStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_total(self) -> float:
        return round(self.drift + float(self.duration_minutes), 2)

    def copy(self) -> StorageTierReview:
        return StorageTierReview(
            code=self.code,
            label=self.label,
            source=self.source,
            watermark=self.watermark,
            created_at=self.created_at,
            column=self.column,
            drift=self.drift,
            cost=self.cost,
            duration_minutes=self.duration_minutes,
            region=self.region,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_storage_tier_review(code: str, label: str) -> StorageTierReview:
    """Starts a storage tier review in status created."""
    return StorageTierReview(
        code=code,
        label=label,
        source="",
        watermark=0,
        created_at=0,
        column="",
        drift=0.0,
        cost=0.0,
        duration_minutes=0,
        region="",
        floor_value=0.0,
        status=StorageTierReviewStatus.CREATED,
    )


class StorageTierReviewRule(Protocol):
    """A rule a storage tier review must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierReview) -> list[str]: ...


@dataclass
class StorageTierReviewLabelLengthRule:
    max_length: int

    def check(self, item: StorageTierReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierReviewRequiredSourceRule:
    message: str

    def check(self, item: StorageTierReview) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierReviewDriftRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierReview) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierReviewCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: StorageTierReview) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierReviewAllowedSourceRule:
    allowed: list[str]

    def check(self, item: StorageTierReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is unknown"]
        return []


@dataclass
class StorageTierReviewWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: StorageTierReview) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierReviewValidator:
    """Runs every rule of a storage tier review."""

    rules: list[StorageTierReviewRule]

    def validate(self, item: StorageTierReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StorageTierReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_review_validator() -> StorageTierReviewValidator:
    return StorageTierReviewValidator(
        rules=[StorageTierReviewLabelLengthRule(max_length=86400), StorageTierReviewRequiredSourceRule(message="storage tier review needs a value"), StorageTierReviewDriftRangeRule(min=1.2, max=2571.6), StorageTierReviewCreatedAtRangeRule(min=32, max=255), StorageTierReviewAllowedSourceRule(allowed=["fallback"]), StorageTierReviewWatermarkRangeRule(min=64, max=86400)],
    )


class StorageTierReviewStore(Protocol):
    """Keeps storage tier reviews by code."""

    def find(self, code: str) -> StorageTierReview | None: ...

    def save(self, item: StorageTierReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierReview]: ...


@dataclass
class MemoryStorageTierReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierReview]
    order: list[str]

    def find(self, code: str) -> StorageTierReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierReview) -> None:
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

    def list(self) -> list[StorageTierReview]:
        out: list[StorageTierReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_review_store() -> StorageTierReviewStore:
    return MemoryStorageTierReviewStore(items={}, order=[])


@dataclass
class CachedStorageTierReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierReviewStore
    entries: dict[str, StorageTierReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierReview]:
        return self.inner.list()


def new_cached_storage_tier_review_store(
    inner: MemoryStorageTierReviewStore,
    ttl: int,
    clock: Clock,
) -> StorageTierReviewStore:
    return CachedStorageTierReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StorageTierReviewQuery:
    """Selects storage tier reviews. Empty fields match all."""

    source: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierReview) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierReview]) -> list[StorageTierReview]:
        matched: list[StorageTierReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_reviews(
    store: StorageTierReviewStore,
    query: StorageTierReviewQuery,
) -> list[StorageTierReview]:
    return query.apply(store.list())


class StorageTierReviewModifier(Protocol):
    """One step of the storage tier review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierReview, value: float) -> float: ...


@dataclass
class FlaggedStorageTierReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StorageTierReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceStorageTierReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: StorageTierReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentStorageTierReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StorageTierReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStorageTierReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StorageTierReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StorageTierReviewEngine:
    """Runs the storage tier review steps in order and keeps a trace of each."""

    steps: list[StorageTierReviewModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StorageTierReview) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[StorageTierReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_storage_tier_review_engine(flags: Registry) -> StorageTierReviewEngine:
    return StorageTierReviewEngine(
        steps=[FlaggedStorageTierReviewAdjuster(flags=flags, flag="storage-tier-review-fallback", percent=2.6), SourceStorageTierReviewAdjuster(factors={"retail": 0.98, "online": 1.39, "south": 1.38}), PercentStorageTierReviewAdjuster(percent=20.2), TieredStorageTierReviewAdjuster(bounds=[1169.0, 4507.0, 8079.0], rates=[0.88, 0.95, 1.11])],
        trace=[],
        floor=4.9,
        ceiling=77719.8,
    )


@dataclass
class StorageTierReviewView:
    """How screens and exports show a storage tier review."""

    code: str
    label: str
    source_text: str
    watermark_text: str
    created_at: str
    column_text: str
    drift: str
    cost: str
    duration_minutes: str
    region: str
    floor_value: str
    status_label: str


def to_storage_tier_review_view(item: StorageTierReview) -> StorageTierReviewView:
    return StorageTierReviewView(
        code=item.code,
        label=item.label,
        source_text=item.source,
        watermark_text=str(item.watermark),
        created_at=str(item.created_at),
        column_text=truncate(item.column, 40),
        drift=format(item.drift, ".2f"),
        cost=format(item.cost, ".2f"),
        duration_minutes=str(item.duration_minutes),
        region=item.region,
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_review_views(items: list[StorageTierReview]) -> list[StorageTierReviewView]:
    views: list[StorageTierReviewView] = []
    for item in items:
        views.append(to_storage_tier_review_view(item))
    return views


def sum_storage_tier_review_view(view: StorageTierReviewView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_created_at = int(view.created_at)
    parsed_drift = float(view.drift)
    return float(parsed_watermark) + float(parsed_created_at) + parsed_drift


@dataclass
class StorageTierReviewReport:
    """Totals of storage tier reviews by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_storage_tier_review_report(
    title: str,
    items: list[StorageTierReview],
    clock: Clock,
) -> StorageTierReviewReport:
    groups: dict[str, list[StorageTierReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StorageTierReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return StorageTierReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StorageTierReviewWorkflow:
    """Moves storage tier reviews through their life cycle and keeps a journal of what it did."""

    store: StorageTierReviewStore
    validator: StorageTierReviewValidator
    clock: Clock
    journal: list[str]
    engine: StorageTierReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier review {code} not found")
        self.validator.require_valid(item)
        item.move_to(StorageTierReviewStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StorageTierReviewStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier review {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_storage_tier_review_workflow(
    store: StorageTierReviewStore,
    clock: Clock,
    flags: Registry,
) -> StorageTierReviewWorkflow:
    return StorageTierReviewWorkflow(
        store=store,
        validator=default_storage_tier_review_validator(),
        clock=clock,
        journal=[],
        engine=default_storage_tier_review_engine(flags),
    )


def merge_storage_tier_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_storage_tier_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("storage-tier-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
