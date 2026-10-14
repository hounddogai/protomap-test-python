"""Pending check run reviews: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.cycle.incident_request import IncidentRequest
from acme_data.domains.quality.incident.cycle.scheduled_incident_cycle import classify_scheduled_incident_cycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingCheckRunReviewStatus(StrEnum):
    """Where a pending check run review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingCheckRunReview:
    """The record of a pending check run review and its current status."""

    code: str
    title: str
    starts_at: int
    sample_rate: float
    rate: float
    dataset_id: str
    unit: str
    discount: float
    threshold: float
    source: str
    category: str
    status: PendingCheckRunReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCheckRunReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingCheckRunReviewStatus) -> bool:
        match self.status:
            case PendingCheckRunReviewStatus.CREATED:
                match next_:
                    case PendingCheckRunReviewStatus.RETIRED:
                        return True
                return False
            case PendingCheckRunReviewStatus.VALIDATED:
                match next_:
                    case PendingCheckRunReviewStatus.PUBLISHED | PendingCheckRunReviewStatus.RETIRED:
                        return True
                return False
            case PendingCheckRunReviewStatus.PUBLISHED:
                return next_ == PendingCheckRunReviewStatus.RETIRED
        return False

    def move_to(self, next_: PendingCheckRunReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending check run review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_exposure(self) -> float:
        return round(self.sample_rate - float(self.starts_at), 2)

    def copy(self) -> PendingCheckRunReview:
        return PendingCheckRunReview(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            sample_rate=self.sample_rate,
            rate=self.rate,
            dataset_id=self.dataset_id,
            unit=self.unit,
            discount=self.discount,
            threshold=self.threshold,
            source=self.source,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_pending_check_run_review(code: str, title: str) -> PendingCheckRunReview:
    """Starts a pending check run review in status created."""
    return PendingCheckRunReview(
        code=code,
        title=title,
        starts_at=0,
        sample_rate=0.0,
        rate=0.0,
        dataset_id="",
        unit="",
        discount=0.0,
        threshold=0.0,
        source="",
        category="",
        status=PendingCheckRunReviewStatus.CREATED,
    )


class PendingCheckRunReviewRule(Protocol):
    """A rule a pending check run review must pass. Check returns its problems, or none."""

    def check(self, item: PendingCheckRunReview) -> list[str]: ...


@dataclass
class PendingCheckRunReviewRateRangeRule:
    min: float
    max: float

    def check(self, item: PendingCheckRunReview) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingCheckRunReviewCodePrefixRule:
    prefix: str

    def check(self, item: PendingCheckRunReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingCheckRunReviewDatasetIdLengthRule:
    max_length: int

    def check(self, item: PendingCheckRunReview) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCheckRunReviewTitleLengthRule:
    max_length: int

    def check(self, item: PendingCheckRunReview) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCheckRunReviewUnitLengthRule:
    max_length: int

    def check(self, item: PendingCheckRunReview) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCheckRunReviewStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: PendingCheckRunReview) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingCheckRunReviewValidator:
    """Runs every rule of a pending check run review."""

    rules: list[PendingCheckRunReviewRule]

    def validate(self, item: PendingCheckRunReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingCheckRunReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingCheckRunReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_check_run_review_validator() -> PendingCheckRunReviewValidator:
    return PendingCheckRunReviewValidator(
        rules=[PendingCheckRunReviewRateRangeRule(min=8.7, max=2600.3), PendingCheckRunReviewCodePrefixRule(prefix="Q"), PendingCheckRunReviewDatasetIdLengthRule(max_length=255), PendingCheckRunReviewTitleLengthRule(max_length=86400), PendingCheckRunReviewUnitLengthRule(max_length=86400), PendingCheckRunReviewStartsAtRangeRule(min=120, max=86400)],
    )


class PendingCheckRunReviewStore(Protocol):
    """Keeps pending check run reviews by code."""

    def find(self, code: str) -> PendingCheckRunReview | None: ...

    def save(self, item: PendingCheckRunReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingCheckRunReview]: ...


@dataclass
class MemoryPendingCheckRunReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingCheckRunReview]
    order: list[str]

    def find(self, code: str) -> PendingCheckRunReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingCheckRunReview) -> None:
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

    def list(self) -> list[PendingCheckRunReview]:
        out: list[PendingCheckRunReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_check_run_review_store() -> PendingCheckRunReviewStore:
    return MemoryPendingCheckRunReviewStore(items={}, order=[])


@dataclass
class CachedPendingCheckRunReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingCheckRunReviewStore
    entries: dict[str, PendingCheckRunReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingCheckRunReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingCheckRunReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingCheckRunReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingCheckRunReview]:
        return self.inner.list()


def new_cached_pending_check_run_review_store(
    inner: MemoryPendingCheckRunReviewStore,
    ttl: int,
    clock: Clock,
) -> PendingCheckRunReviewStore:
    return CachedPendingCheckRunReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingCheckRunReviewQuery:
    """Selects pending check run reviews. Empty fields match all."""

    unit: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingCheckRunReview) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingCheckRunReview]) -> list[PendingCheckRunReview]:
        matched: list[PendingCheckRunReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_check_run_reviews(
    store: PendingCheckRunReviewStore,
    query: PendingCheckRunReviewQuery,
) -> list[PendingCheckRunReview]:
    return query.apply(store.list())


@dataclass
class PendingCheckRunReviewView:
    """How screens and exports show a pending check run review."""

    code: str
    title: str
    starts_at: str
    sample_rate: str
    rate: str
    dataset_id: str
    unit: str
    discount: str
    threshold: str
    source_text: str
    category: str
    status_label: str


def to_pending_check_run_review_view(item: PendingCheckRunReview) -> PendingCheckRunReviewView:
    return PendingCheckRunReviewView(
        code=truncate(item.code, 64),
        title=item.title,
        starts_at=str(item.starts_at),
        sample_rate=format(item.sample_rate, ".2f"),
        rate=format(item.rate, ".2f"),
        dataset_id=item.dataset_id,
        unit=truncate(item.unit, 64),
        discount=format(item.discount, ".2f"),
        threshold=format(item.threshold, ".2f"),
        source_text=item.source,
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_pending_check_run_review_views(items: list[PendingCheckRunReview]) -> list[PendingCheckRunReviewView]:
    views: list[PendingCheckRunReviewView] = []
    for item in items:
        views.append(to_pending_check_run_review_view(item))
    return views


def sum_pending_check_run_review_view(view: PendingCheckRunReviewView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_sample_rate = float(view.sample_rate)
    parsed_rate = float(view.rate)
    return float(parsed_starts_at) + parsed_sample_rate + parsed_rate


@dataclass
class PendingCheckRunReviewReport:
    """Totals of pending check run reviews by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_pending_check_run_review_report(
    title: str,
    items: list[PendingCheckRunReview],
    clock: Clock,
) -> PendingCheckRunReviewReport:
    groups: dict[str, list[PendingCheckRunReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingCheckRunReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return PendingCheckRunReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingCheckRunReviewDesk:
    """Moves pending check run reviews through their life cycle and keeps a journal of what it did."""

    store: PendingCheckRunReviewStore
    validator: PendingCheckRunReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending check run review {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingCheckRunReviewStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending check run review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingCheckRunReviewStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_pending_check_run_review_desk(store: PendingCheckRunReviewStore, clock: Clock) -> PendingCheckRunReviewDesk:
    return PendingCheckRunReviewDesk(
        store=store,
        validator=default_pending_check_run_review_validator(),
        clock=clock,
        journal=[],
    )


def probe_pending_check_run_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-check-run-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_check_run_review_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_pending_check_run_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_incident_requests_for_review(items: list[IncidentRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_pending_check_run_reviews_from_request(items: list[IncidentRequest]) -> list[PendingCheckRunReview]:
    out: list[PendingCheckRunReview] = []
    for item in items:
        derived = new_pending_check_run_review(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_pending_check_run_review(item: PendingCheckRunReview) -> str:
    return classify_scheduled_incident_cycle(item.adjusted_exposure())
