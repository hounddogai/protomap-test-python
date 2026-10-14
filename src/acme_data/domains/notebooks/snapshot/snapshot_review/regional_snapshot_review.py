"""Regional snapshot reviews: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalSnapshotReviewStatus(StrEnum):
    """Where a regional snapshot review is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalSnapshotReview:
    """A regional snapshot review. Its code is unique within a tenant."""

    code: str
    title: str
    ratio: float
    accuracy: float
    revision: int
    name: str
    job_id: str
    sample_rate: float
    minimum: float
    archived: bool
    status: RegionalSnapshotReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalSnapshotReviewStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalSnapshotReviewStatus) -> bool:
        match self.status:
            case RegionalSnapshotReviewStatus.REQUESTED:
                return next_ == RegionalSnapshotReviewStatus.GRANTED
            case RegionalSnapshotReviewStatus.GRANTED:
                return next_ == RegionalSnapshotReviewStatus.REVOKED
            case RegionalSnapshotReviewStatus.REVOKED:
                match next_:
                    case RegionalSnapshotReviewStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalSnapshotReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional snapshot review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'regional snapshot review'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.accuracy * float(self.revision), 2)

    def copy(self) -> RegionalSnapshotReview:
        return RegionalSnapshotReview(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            accuracy=self.accuracy,
            revision=self.revision,
            name=self.name,
            job_id=self.job_id,
            sample_rate=self.sample_rate,
            minimum=self.minimum,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_snapshot_review(code: str, title: str) -> RegionalSnapshotReview:
    """Starts a regional snapshot review in status requested."""
    return RegionalSnapshotReview(
        code=code,
        title=title,
        ratio=0.0,
        accuracy=0.0,
        revision=0,
        name="",
        job_id="",
        sample_rate=0.0,
        minimum=0.0,
        archived=False,
        status=RegionalSnapshotReviewStatus.REQUESTED,
    )


class RegionalSnapshotReviewRule(Protocol):
    """A rule a regional snapshot review must pass. Check returns its problems, or none."""

    def check(self, item: RegionalSnapshotReview) -> list[str]: ...


@dataclass
class RegionalSnapshotReviewRequiredCodeRule:
    message: str

    def check(self, item: RegionalSnapshotReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalSnapshotReviewRequiredNameRule:
    message: str

    def check(self, item: RegionalSnapshotReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalSnapshotReviewArchivedGuardRule:
    limit: float

    def check(self, item: RegionalSnapshotReview) -> list[str]:
        if item.archived and item.ratio > self.limit:
            return [f"ratio {item.ratio} exceeds {self.limit} while archived"]
        return []


@dataclass
class RegionalSnapshotReviewRequiredTitleRule:
    message: str

    def check(self, item: RegionalSnapshotReview) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalSnapshotReviewTitleLengthRule:
    max_length: int

    def check(self, item: RegionalSnapshotReview) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalSnapshotReviewValidator:
    """Runs every rule of a regional snapshot review."""

    rules: list[RegionalSnapshotReviewRule]

    def validate(self, item: RegionalSnapshotReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalSnapshotReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalSnapshotReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_snapshot_review_validator() -> RegionalSnapshotReviewValidator:
    return RegionalSnapshotReviewValidator(
        rules=[RegionalSnapshotReviewRequiredCodeRule(message="regional snapshot review needs an entry"), RegionalSnapshotReviewRequiredNameRule(message="regional snapshot review needs this field"), RegionalSnapshotReviewArchivedGuardRule(limit=8.9), RegionalSnapshotReviewRequiredTitleRule(message="regional snapshot review needs an entry"), RegionalSnapshotReviewTitleLengthRule(max_length=120)],
    )


class RegionalSnapshotReviewStore(Protocol):
    """Keeps regional snapshot reviews by code."""

    def find(self, code: str) -> RegionalSnapshotReview | None: ...

    def save(self, item: RegionalSnapshotReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalSnapshotReview]: ...


@dataclass
class MemoryRegionalSnapshotReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalSnapshotReview]
    order: list[str]

    def find(self, code: str) -> RegionalSnapshotReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalSnapshotReview) -> None:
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

    def list(self) -> list[RegionalSnapshotReview]:
        out: list[RegionalSnapshotReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_snapshot_review_store() -> RegionalSnapshotReviewStore:
    return MemoryRegionalSnapshotReviewStore(items={}, order=[])


@dataclass
class CachedRegionalSnapshotReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalSnapshotReviewStore
    entries: dict[str, RegionalSnapshotReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalSnapshotReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalSnapshotReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalSnapshotReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalSnapshotReview]:
        return self.inner.list()


def new_cached_regional_snapshot_review_store(
    inner: MemoryRegionalSnapshotReviewStore,
    ttl: int,
    clock: Clock,
) -> RegionalSnapshotReviewStore:
    return CachedRegionalSnapshotReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalSnapshotReviewQuery:
    """Selects regional snapshot reviews. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalSnapshotReview) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalSnapshotReview]) -> list[RegionalSnapshotReview]:
        matched: list[RegionalSnapshotReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_snapshot_reviews(
    store: RegionalSnapshotReviewStore,
    query: RegionalSnapshotReviewQuery,
) -> list[RegionalSnapshotReview]:
    return query.apply(store.list())


class RegionalSnapshotReviewStep(Protocol):
    """One step of the regional snapshot review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalSnapshotReview, value: float) -> float: ...


@dataclass
class PercentRegionalSnapshotReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalSnapshotReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalSnapshotReviewAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: RegionalSnapshotReview, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class MinimumRegionalSnapshotReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalSnapshotReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalSnapshotReviewEngine:
    """Runs the regional snapshot review steps in order and keeps a trace of each."""

    steps: list[RegionalSnapshotReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalSnapshotReview) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[RegionalSnapshotReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_snapshot_review_engine() -> RegionalSnapshotReviewEngine:
    return RegionalSnapshotReviewEngine(
        steps=[PercentRegionalSnapshotReviewAdjuster(percent=-4.5), RegionalSnapshotReviewAccuracyOffsetAdjuster(weight=0.77), MinimumRegionalSnapshotReviewAdjuster(minimum=16.7)],
        trace=[],
        floor=3.2,
        ceiling=28978.3,
    )


@dataclass
class RegionalSnapshotReviewView:
    """How screens and exports show a regional snapshot review."""

    code: str
    title: str
    ratio: str
    accuracy: str
    revision: str
    name: str
    job_id: str
    sample_rate: str
    minimum: str
    archived: str
    status_label: str


def to_regional_snapshot_review_view(item: RegionalSnapshotReview) -> RegionalSnapshotReviewView:
    return RegionalSnapshotReviewView(
        code=item.code,
        title=item.title,
        ratio=format(item.ratio, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        revision=str(item.revision),
        name=item.name,
        job_id=truncate(item.job_id, 120),
        sample_rate=format(item.sample_rate, ".2f"),
        minimum=format(item.minimum, ".2f"),
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_regional_snapshot_review_views(items: list[RegionalSnapshotReview]) -> list[RegionalSnapshotReviewView]:
    views: list[RegionalSnapshotReviewView] = []
    for item in items:
        views.append(to_regional_snapshot_review_view(item))
    return views


def sum_regional_snapshot_review_view(view: RegionalSnapshotReviewView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_accuracy = float(view.accuracy)
    parsed_revision = int(view.revision)
    return parsed_ratio + parsed_accuracy + float(parsed_revision)


@dataclass
class RegionalSnapshotReviewReport:
    """Totals of regional snapshot reviews by title."""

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


def build_regional_snapshot_review_report(
    title: str,
    items: list[RegionalSnapshotReview],
    clock: Clock,
) -> RegionalSnapshotReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return RegionalSnapshotReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_regional_snapshot_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-snapshot-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_snapshot_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_snapshot_review_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def regional_snapshot_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
