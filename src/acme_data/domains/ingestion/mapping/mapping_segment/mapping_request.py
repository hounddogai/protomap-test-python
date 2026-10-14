"""Mapping requests: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.segment.rolling_cursor_profile import (
    RollingCursorProfile,
    normalize_rolling_cursor_profile_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MappingRequestStatus(StrEnum):
    """Where a mapping request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class MappingRequest:
    """A mapping request as the mapping team keeps it."""

    code: str
    title: str
    external_ref: str
    ceiling: float
    reviewer: str
    name: str
    status: MappingRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: MappingRequestStatus) -> bool:
        match self.status:
            case MappingRequestStatus.OPEN:
                return next_ == MappingRequestStatus.REOPENED or next_ == MappingRequestStatus.ARCHIVED
            case MappingRequestStatus.IN_REVIEW:
                match next_:
                    case MappingRequestStatus.RESOLVED:
                        return True
                return False
            case MappingRequestStatus.RESOLVED:
                return next_ == MappingRequestStatus.REOPENED
            case MappingRequestStatus.REOPENED:
                return next_ == MappingRequestStatus.ARCHIVED
        return False

    def move_to(self, next_: MappingRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'mapping request'} {self.code}"

    def measured_value(self) -> float:
        return self.ceiling

    def copy(self) -> MappingRequest:
        return MappingRequest(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            ceiling=self.ceiling,
            reviewer=self.reviewer,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_mapping_request(code: str, title: str) -> MappingRequest:
    """Starts a mapping request in status open."""
    return MappingRequest(
        code=code,
        title=title,
        external_ref="",
        ceiling=0.0,
        reviewer="",
        name="",
        status=MappingRequestStatus.OPEN,
    )


class MappingRequestRule(Protocol):
    """A rule a mapping request must pass. Check returns its problems, or none."""

    def check(self, item: MappingRequest) -> list[str]: ...


@dataclass
class MappingRequestReviewerLengthRule:
    max_length: int

    def check(self, item: MappingRequest) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingRequestRequiredReviewerRule:
    message: str

    def check(self, item: MappingRequest) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingRequestRequiredTitleRule:
    message: str

    def check(self, item: MappingRequest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingRequestValidator:
    """Runs every rule of a mapping request."""

    rules: list[MappingRequestRule]

    def validate(self, item: MappingRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MappingRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_request_validator() -> MappingRequestValidator:
    return MappingRequestValidator(
        rules=[MappingRequestReviewerLengthRule(max_length=16), MappingRequestRequiredReviewerRule(message="mapping request needs an entry"), MappingRequestRequiredTitleRule(message="mapping request needs an entry")],
    )


class MappingRequestStore(Protocol):
    """Keeps mapping requests by code."""

    def find(self, code: str) -> MappingRequest | None: ...

    def save(self, item: MappingRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingRequest]: ...


@dataclass
class MemoryMappingRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingRequest]
    order: list[str]

    def find(self, code: str) -> MappingRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingRequest) -> None:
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

    def list(self) -> list[MappingRequest]:
        out: list[MappingRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_request_store() -> MappingRequestStore:
    return MemoryMappingRequestStore(items={}, order=[])


@dataclass
class CachedMappingRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingRequestStore
    entries: dict[str, MappingRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingRequest]:
        return self.inner.list()


def new_cached_mapping_request_store(
    inner: MemoryMappingRequestStore,
    ttl: int,
    clock: Clock,
) -> MappingRequestStore:
    return CachedMappingRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingRequestQuery:
    """Selects mapping requests. Empty fields match all."""

    title: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: MappingRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingRequest]) -> list[MappingRequest]:
        matched: list[MappingRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_requests(store: MappingRequestStore, query: MappingRequestQuery) -> list[MappingRequest]:
    return query.apply(store.list())


class MappingRequestFactor(Protocol):
    """One step of the mapping request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingRequest, value: float) -> float: ...


@dataclass
class TieredMappingRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MappingRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapMappingRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MappingRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingMappingRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MappingRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MappingRequestEngine:
    """Runs the mapping request steps in order and keeps a trace of each."""

    steps: list[MappingRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: MappingRequest) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MappingRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_mapping_request_engine() -> MappingRequestEngine:
    return MappingRequestEngine(
        steps=[TieredMappingRequestAdjuster(bounds=[909.0, 7265.0, 9306.0, 9418.0], rates=[1.03, 0.99, 0.99, 1.12]), CapMappingRequestAdjuster(cap=41866.0), RoundingMappingRequestAdjuster(step=0.5)],
        trace=[],
        floor=1.1,
        ceiling=26597.2,
    )


@dataclass
class MappingRequestView:
    """How screens and exports show a mapping request."""

    code: str
    title: str
    external_ref: str
    ceiling: str
    reviewer: str
    name: str
    status_label: str


def to_mapping_request_view(item: MappingRequest) -> MappingRequestView:
    return MappingRequestView(
        code=truncate(item.code, 120),
        title=truncate(item.title, 80),
        external_ref=item.external_ref,
        ceiling=format(item.ceiling, ".2f"),
        reviewer=item.reviewer,
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_mapping_request_views(items: list[MappingRequest]) -> list[MappingRequestView]:
    views: list[MappingRequestView] = []
    for item in items:
        views.append(to_mapping_request_view(item))
    return views


def sum_mapping_request_view(view: MappingRequestView) -> float:
    parsed_ceiling = float(view.ceiling)
    return parsed_ceiling


@dataclass
class MappingRequestReport:
    """Totals of mapping requests by title."""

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


def build_mapping_request_report(title: str, items: list[MappingRequest], clock: Clock) -> MappingRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return MappingRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def mapping_request_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def mapping_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rolling_cursor_profiles_for_request(items: list[RollingCursorProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_mapping_requests_from_profile(items: list[RollingCursorProfile]) -> list[MappingRequest]:
    out: list[MappingRequest] = []
    for item in items:
        derived = new_mapping_request(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_mapping_request(item: MappingRequest) -> str:
    return normalize_rolling_cursor_profile_code(item.code)
