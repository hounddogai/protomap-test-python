"""Profile requests: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.segment.fallback_quarantine_estimate import (
    classify_fallback_quarantine_estimate,
)
from acme_data.domains.quality.quarantine.segment.quarantine_segment import QuarantineSegment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ProfileRequestStatus(StrEnum):
    """Where a profile request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ProfileRequest:
    """A profile request as the profile team keeps it."""

    code: str
    title: str
    attributes: dict[str, str]
    row_count: int
    threshold: float
    limit: int
    minimum: float
    job_id: str
    budget: float
    approved: bool
    starts_at: int
    status: ProfileRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ProfileRequestStatus) -> bool:
        match self.status:
            case ProfileRequestStatus.PLANNED:
                return next_ == ProfileRequestStatus.SCHEDULED or next_ == ProfileRequestStatus.CANCELLED
            case ProfileRequestStatus.SCHEDULED:
                return next_ == ProfileRequestStatus.COMPLETED
            case ProfileRequestStatus.IN_PROGRESS:
                return next_ == ProfileRequestStatus.COMPLETED or next_ == ProfileRequestStatus.CANCELLED
            case ProfileRequestStatus.COMPLETED:
                match next_:
                    case ProfileRequestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ProfileRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'profile request'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(float(self.starts_at) * self.threshold, 2)

    def copy(self) -> ProfileRequest:
        return ProfileRequest(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            row_count=self.row_count,
            threshold=self.threshold,
            limit=self.limit,
            minimum=self.minimum,
            job_id=self.job_id,
            budget=self.budget,
            approved=self.approved,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_profile_request(code: str, title: str) -> ProfileRequest:
    """Starts a profile request in status planned."""
    return ProfileRequest(
        code=code,
        title=title,
        attributes={},
        row_count=0,
        threshold=0.0,
        limit=0,
        minimum=0.0,
        job_id="",
        budget=0.0,
        approved=False,
        starts_at=0,
        status=ProfileRequestStatus.PLANNED,
    )


class ProfileRequestRule(Protocol):
    """A rule a profile request must pass. Check returns its problems, or none."""

    def check(self, item: ProfileRequest) -> list[str]: ...


@dataclass
class ProfileRequestRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ProfileRequest) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ProfileRequestThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ProfileRequest) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ProfileRequestMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ProfileRequest) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class ProfileRequestAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ProfileRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is stale"]
        return []


@dataclass
class ProfileRequestRequiredJobIdRule:
    message: str

    def check(self, item: ProfileRequest) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileRequestLimitRangeRule:
    min: int
    max: int

    def check(self, item: ProfileRequest) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class ProfileRequestValidator:
    """Runs every rule of a profile request."""

    rules: list[ProfileRequestRule]

    def validate(self, item: ProfileRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ProfileRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_request_validator() -> ProfileRequestValidator:
    return ProfileRequestValidator(
        rules=[ProfileRequestRowCountRangeRule(min=64, max=86400), ProfileRequestThresholdRangeRule(min=9.7, max=880.6), ProfileRequestMinimumRangeRule(min=3.1, max=341.5), ProfileRequestAllowedTitleRule(allowed=["strict", "lenient"]), ProfileRequestRequiredJobIdRule(message="profile request needs an entry"), ProfileRequestLimitRangeRule(min=32, max=3600)],
    )


class ProfileRequestStore(Protocol):
    """Keeps profile requests by code."""

    def find(self, code: str) -> ProfileRequest | None: ...

    def save(self, item: ProfileRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileRequest]: ...


@dataclass
class MemoryProfileRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileRequest]
    order: list[str]

    def find(self, code: str) -> ProfileRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileRequest) -> None:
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

    def list(self) -> list[ProfileRequest]:
        out: list[ProfileRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_request_store() -> ProfileRequestStore:
    return MemoryProfileRequestStore(items={}, order=[])


@dataclass
class CachedProfileRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileRequestStore
    entries: dict[str, ProfileRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileRequest]:
        return self.inner.list()


def new_cached_profile_request_store(
    inner: MemoryProfileRequestStore,
    ttl: int,
    clock: Clock,
) -> ProfileRequestStore:
    return CachedProfileRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileRequestQuery:
    """Selects profile requests. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileRequest]) -> list[ProfileRequest]:
        matched: list[ProfileRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_requests(store: ProfileRequestStore, query: ProfileRequestQuery) -> list[ProfileRequest]:
    return query.apply(store.list())


class ProfileRequestAdjuster(Protocol):
    """One step of the profile request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileRequest, value: float) -> float: ...


@dataclass
class FlaggedProfileRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ProfileRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleProfileRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ProfileRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredProfileRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ProfileRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapProfileRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ProfileRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ProfileRequestEngine:
    """Runs the profile request steps in order and keeps a trace of each."""

    steps: list[ProfileRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ProfileRequest) -> float:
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

    def evaluate_all(self, items: list[ProfileRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_profile_request_engine(flags: Registry) -> ProfileRequestEngine:
    return ProfileRequestEngine(
        steps=[FlaggedProfileRequestAdjuster(flags=flags, flag="profile-request-legacy", percent=2.0), TitleProfileRequestAdjuster(factors={"retail": 1.09, "east": 0.81}), TieredProfileRequestAdjuster(bounds=[4773.0, 5885.0], rates=[1.06, 0.84]), CapProfileRequestAdjuster(cap=32054.0)],
        trace=[],
        floor=0.5,
        ceiling=92348.5,
    )


@dataclass
class ProfileRequestView:
    """How screens and exports show a profile request."""

    code: str
    title: str
    row_count: str
    threshold_text: str
    limit_text: str
    minimum: str
    job_id: str
    budget: str
    approved: str
    starts_at: str
    status_label: str


def to_profile_request_view(item: ProfileRequest) -> ProfileRequestView:
    return ProfileRequestView(
        code=item.code,
        title=truncate(item.title, 120),
        row_count=str(item.row_count),
        threshold_text=format(item.threshold, ".2f"),
        limit_text=str(item.limit),
        minimum=format(item.minimum, ".2f"),
        job_id=item.job_id,
        budget=format(item.budget, ".2f"),
        approved=f"{item.approved}",
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_profile_request_views(items: list[ProfileRequest]) -> list[ProfileRequestView]:
    views: list[ProfileRequestView] = []
    for item in items:
        views.append(to_profile_request_view(item))
    return views


def sum_profile_request_view(view: ProfileRequestView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_threshold = float(view.threshold_text)
    parsed_limit = int(view.limit_text)
    return float(parsed_row_count) + parsed_threshold + float(parsed_limit)


@dataclass
class ProfileRequestReport:
    """Totals of profile requests by title."""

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


def build_profile_request_report(title: str, items: list[ProfileRequest], clock: Clock) -> ProfileRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return ProfileRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def profile_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 80073.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 80073.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_profile_request_code(code: str) -> str:
    """Puts a profile request code in its canonical PR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PR-"):
        return clean
    return f"PR-{clean.replace(' ', '-')}"


def summarize_quarantine_segments_for_request(items: list[QuarantineSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_profile_requests_from_segment(items: list[QuarantineSegment]) -> list[ProfileRequest]:
    out: list[ProfileRequest] = []
    for item in items:
        derived = new_profile_request(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_profile_request(item: ProfileRequest) -> str:
    return classify_fallback_quarantine_estimate(item.weighted_total())
