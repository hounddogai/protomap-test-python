"""Legacy consent reviews: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyConsentReviewStatus(StrEnum):
    """Where a legacy consent review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyConsentReview:
    """One legacy consent review, with what the planners need to act on it."""

    code: str
    name: str
    sequence: int
    segment: str
    region: str
    expires_at: int
    weight: float
    row_count: int
    timezone: str
    floor_value: float
    threshold: float
    status: LegacyConsentReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyConsentReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyConsentReviewStatus) -> bool:
        match self.status:
            case LegacyConsentReviewStatus.DRAFT:
                match next_:
                    case LegacyConsentReviewStatus.SUSPENDED | LegacyConsentReviewStatus.CLOSED:
                        return True
                return False
            case LegacyConsentReviewStatus.PENDING:
                match next_:
                    case LegacyConsentReviewStatus.SUSPENDED | LegacyConsentReviewStatus.CLOSED:
                        return True
                return False
            case LegacyConsentReviewStatus.ACTIVE:
                return next_ == LegacyConsentReviewStatus.SUSPENDED or next_ == LegacyConsentReviewStatus.CLOSED
            case LegacyConsentReviewStatus.SUSPENDED:
                return next_ == LegacyConsentReviewStatus.CLOSED
        return False

    def move_to(self, next_: LegacyConsentReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy consent review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'legacy consent review'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.sequence) * float(self.expires_at), 2)

    def copy(self) -> LegacyConsentReview:
        return LegacyConsentReview(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            segment=self.segment,
            region=self.region,
            expires_at=self.expires_at,
            weight=self.weight,
            row_count=self.row_count,
            timezone=self.timezone,
            floor_value=self.floor_value,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_legacy_consent_review(code: str, name: str) -> LegacyConsentReview:
    """Starts a legacy consent review in status draft."""
    return LegacyConsentReview(
        code=code,
        name=name,
        sequence=0,
        segment="",
        region="",
        expires_at=0,
        weight=0.0,
        row_count=0,
        timezone="",
        floor_value=0.0,
        threshold=0.0,
        status=LegacyConsentReviewStatus.DRAFT,
    )


class LegacyConsentReviewRule(Protocol):
    """A rule a legacy consent review must pass. Check returns its problems, or none."""

    def check(self, item: LegacyConsentReview) -> list[str]: ...


@dataclass
class LegacyConsentReviewCodePrefixRule:
    prefix: str

    def check(self, item: LegacyConsentReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyConsentReviewRequiredRegionRule:
    message: str

    def check(self, item: LegacyConsentReview) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyConsentReviewRequiredNameRule:
    message: str

    def check(self, item: LegacyConsentReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyConsentReviewValidator:
    """Runs every rule of a legacy consent review."""

    rules: list[LegacyConsentReviewRule]

    def validate(self, item: LegacyConsentReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyConsentReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyConsentReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_consent_review_validator() -> LegacyConsentReviewValidator:
    return LegacyConsentReviewValidator(
        rules=[LegacyConsentReviewCodePrefixRule(prefix="OPS"), LegacyConsentReviewRequiredRegionRule(message="legacy consent review needs a value"), LegacyConsentReviewRequiredNameRule(message="legacy consent review needs an entry")],
    )


class LegacyConsentReviewStore(Protocol):
    """Keeps legacy consent reviews by code."""

    def find(self, code: str) -> LegacyConsentReview | None: ...

    def save(self, item: LegacyConsentReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyConsentReview]: ...


@dataclass
class MemoryLegacyConsentReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyConsentReview]
    order: list[str]

    def find(self, code: str) -> LegacyConsentReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyConsentReview) -> None:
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

    def list(self) -> list[LegacyConsentReview]:
        out: list[LegacyConsentReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_consent_review_store() -> LegacyConsentReviewStore:
    return MemoryLegacyConsentReviewStore(items={}, order=[])


@dataclass
class CachedLegacyConsentReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyConsentReviewStore
    entries: dict[str, LegacyConsentReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyConsentReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyConsentReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyConsentReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyConsentReview]:
        return self.inner.list()


def new_cached_legacy_consent_review_store(
    inner: MemoryLegacyConsentReviewStore,
    ttl: int,
    clock: Clock,
) -> LegacyConsentReviewStore:
    return CachedLegacyConsentReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyConsentReviewQuery:
    """Selects legacy consent reviews. Empty fields match all."""

    segment: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyConsentReview) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyConsentReview]) -> list[LegacyConsentReview]:
        matched: list[LegacyConsentReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_consent_reviews(
    store: LegacyConsentReviewStore,
    query: LegacyConsentReviewQuery,
) -> list[LegacyConsentReview]:
    return query.apply(store.list())


class LegacyConsentReviewAdjuster(Protocol):
    """One step of the legacy consent review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyConsentReview, value: float) -> float: ...


@dataclass
class CapLegacyConsentReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyConsentReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyConsentReviewSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: LegacyConsentReview, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class MinimumLegacyConsentReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyConsentReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingLegacyConsentReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyConsentReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyConsentReviewEngine:
    """Runs the legacy consent review steps in order and keeps a trace of each."""

    steps: list[LegacyConsentReviewAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyConsentReview) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[LegacyConsentReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_consent_review_engine() -> LegacyConsentReviewEngine:
    return LegacyConsentReviewEngine(
        steps=[CapLegacyConsentReviewAdjuster(cap=19174.0), LegacyConsentReviewSequenceOffsetAdjuster(weight=0.94), MinimumLegacyConsentReviewAdjuster(minimum=30.0), RoundingLegacyConsentReviewAdjuster(step=0.5)],
        trace=[],
        floor=3.3,
        ceiling=83042.2,
    )


@dataclass
class LegacyConsentReviewView:
    """How screens and exports show a legacy consent review."""

    code: str
    name_text: str
    sequence: str
    segment: str
    region: str
    expires_at_text: str
    weight: str
    row_count_text: str
    timezone: str
    floor_value: str
    threshold_text: str
    status_label: str


def to_legacy_consent_review_view(item: LegacyConsentReview) -> LegacyConsentReviewView:
    return LegacyConsentReviewView(
        code=item.code,
        name_text=truncate(item.name, 64),
        sequence=str(item.sequence),
        segment=item.segment,
        region=item.region,
        expires_at_text=str(item.expires_at),
        weight=format(item.weight, ".2f"),
        row_count_text=str(item.row_count),
        timezone=truncate(item.timezone, 80),
        floor_value=format(item.floor_value, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_consent_review_views(items: list[LegacyConsentReview]) -> list[LegacyConsentReviewView]:
    views: list[LegacyConsentReviewView] = []
    for item in items:
        views.append(to_legacy_consent_review_view(item))
    return views


def sum_legacy_consent_review_view(view: LegacyConsentReviewView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_expires_at = int(view.expires_at_text)
    parsed_weight = float(view.weight)
    return float(parsed_sequence) + float(parsed_expires_at) + parsed_weight


@dataclass
class LegacyConsentReviewReport:
    """Totals of legacy consent reviews by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_legacy_consent_review_report(
    title: str,
    items: list[LegacyConsentReview],
    clock: Clock,
) -> LegacyConsentReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LegacyConsentReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_legacy_consent_review(score: float) -> str:
    """Names the band a legacy consent review score falls in."""
    if score < 10.0:
        return "minimal"
    if score < 79.7:
        return "critical"
    return "high"


def merge_legacy_consent_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_consent_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29028.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29028.0:
            break
        spent += amount
        accepted += 1
    return accepted
