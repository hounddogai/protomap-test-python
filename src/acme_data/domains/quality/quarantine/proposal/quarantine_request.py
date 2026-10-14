"""Quarantine requests: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.cycle.capped_profile_cycle import (
    CappedProfileCycle,
    capped_profile_cycle_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QuarantineRequestStatus(StrEnum):
    """Where a quarantine request is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class QuarantineRequest:
    """The record of a quarantine request and its current status."""

    code: str
    name: str
    ends_at: int
    locale: str
    title: str
    watermark: int
    attributes: dict[str, str]
    column: str
    country: str
    model_id: str
    status: QuarantineRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineRequestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: QuarantineRequestStatus) -> bool:
        match self.status:
            case QuarantineRequestStatus.NEW:
                return next_ == QuarantineRequestStatus.RUNNING
            case QuarantineRequestStatus.QUEUED:
                return next_ == QuarantineRequestStatus.DONE
            case QuarantineRequestStatus.RUNNING:
                match next_:
                    case QuarantineRequestStatus.DONE | QuarantineRequestStatus.FAILED:
                        return True
                return False
            case QuarantineRequestStatus.DONE:
                return next_ == QuarantineRequestStatus.FAILED
        return False

    def move_to(self, next_: QuarantineRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_exposure(self) -> float:
        return round(float(self.ends_at) - float(self.watermark), 2)

    def copy(self) -> QuarantineRequest:
        return QuarantineRequest(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            locale=self.locale,
            title=self.title,
            watermark=self.watermark,
            attributes=self.attributes,
            column=self.column,
            country=self.country,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_quarantine_request(code: str, name: str) -> QuarantineRequest:
    """Starts a quarantine request in status new."""
    return QuarantineRequest(
        code=code,
        name=name,
        ends_at=0,
        locale="",
        title="",
        watermark=0,
        attributes={},
        column="",
        country="",
        model_id="",
        status=QuarantineRequestStatus.NEW,
    )


class QuarantineRequestRule(Protocol):
    """A rule a quarantine request must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineRequest) -> list[str]: ...


@dataclass
class QuarantineRequestLocaleLengthRule:
    max_length: int

    def check(self, item: QuarantineRequest) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineRequestCodePrefixRule:
    prefix: str

    def check(self, item: QuarantineRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QuarantineRequestAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: QuarantineRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is above maximum"]
        return []


@dataclass
class QuarantineRequestRequiredTitleRule:
    message: str

    def check(self, item: QuarantineRequest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineRequestRequiredLocaleRule:
    message: str

    def check(self, item: QuarantineRequest) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineRequestCodeLengthRule:
    max_length: int

    def check(self, item: QuarantineRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineRequestValidator:
    """Runs every rule of a quarantine request."""

    rules: list[QuarantineRequestRule]

    def validate(self, item: QuarantineRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_request_validator() -> QuarantineRequestValidator:
    return QuarantineRequestValidator(
        rules=[QuarantineRequestLocaleLengthRule(max_length=1000), QuarantineRequestCodePrefixRule(prefix="ACM"), QuarantineRequestAllowedLocaleRule(allowed=["rolling", "fallback", "manual"]), QuarantineRequestRequiredTitleRule(message="quarantine request needs this field"), QuarantineRequestRequiredLocaleRule(message="quarantine request needs a value"), QuarantineRequestCodeLengthRule(max_length=80)],
    )


class QuarantineRequestStore(Protocol):
    """Keeps quarantine requests by code."""

    def find(self, code: str) -> QuarantineRequest | None: ...

    def save(self, item: QuarantineRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineRequest]: ...


@dataclass
class MemoryQuarantineRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineRequest]
    order: list[str]

    def find(self, code: str) -> QuarantineRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineRequest) -> None:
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

    def list(self) -> list[QuarantineRequest]:
        out: list[QuarantineRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_request_store() -> QuarantineRequestStore:
    return MemoryQuarantineRequestStore(items={}, order=[])


@dataclass
class CachedQuarantineRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineRequestStore
    entries: dict[str, QuarantineRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineRequest]:
        return self.inner.list()


def new_cached_quarantine_request_store(
    inner: MemoryQuarantineRequestStore,
    ttl: int,
    clock: Clock,
) -> QuarantineRequestStore:
    return CachedQuarantineRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineRequestQuery:
    """Selects quarantine requests. Empty fields match all."""

    locale: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineRequest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineRequest]) -> list[QuarantineRequest]:
        matched: list[QuarantineRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_requests(
    store: QuarantineRequestStore,
    query: QuarantineRequestQuery,
) -> list[QuarantineRequest]:
    return query.apply(store.list())


class QuarantineRequestFactor(Protocol):
    """One step of the quarantine request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineRequest, value: float) -> float: ...


@dataclass
class CapQuarantineRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QuarantineRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LocaleQuarantineRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: QuarantineRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedQuarantineRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QuarantineRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QuarantineRequestEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: QuarantineRequest, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class QuarantineRequestEngine:
    """Runs the quarantine request steps in order and keeps a trace of each."""

    steps: list[QuarantineRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QuarantineRequest) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QuarantineRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_quarantine_request_engine(flags: Registry) -> QuarantineRequestEngine:
    return QuarantineRequestEngine(
        steps=[CapQuarantineRequestAdjuster(cap=29971.0), LocaleQuarantineRequestAdjuster(factors={"online": 0.9, "south": 0.89, "central": 0.88}), FlaggedQuarantineRequestAdjuster(flags=flags, flag="quarantine-request-seasonal", percent=8.6), QuarantineRequestEndsAtOffsetAdjuster(weight=1.41)],
        trace=[],
        floor=3.6,
        ceiling=85001.2,
    )


@dataclass
class QuarantineRequestView:
    """How screens and exports show a quarantine request."""

    code: str
    name: str
    ends_at: str
    locale: str
    title: str
    watermark: str
    column: str
    country: str
    model_id: str
    status_label: str


def to_quarantine_request_view(item: QuarantineRequest) -> QuarantineRequestView:
    return QuarantineRequestView(
        code=item.code,
        name=item.name,
        ends_at=str(item.ends_at),
        locale=item.locale,
        title=item.title,
        watermark=str(item.watermark),
        column=item.column,
        country=item.country,
        model_id=truncate(item.model_id, 64),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_request_views(items: list[QuarantineRequest]) -> list[QuarantineRequestView]:
    views: list[QuarantineRequestView] = []
    for item in items:
        views.append(to_quarantine_request_view(item))
    return views


def sum_quarantine_request_view(view: QuarantineRequestView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_watermark = int(view.watermark)
    return float(parsed_ends_at) + float(parsed_watermark)


@dataclass
class QuarantineRequestReport:
    """Totals of quarantine requests by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_quarantine_request_report(
    title: str,
    items: list[QuarantineRequest],
    clock: Clock,
) -> QuarantineRequestReport:
    groups: dict[str, list[QuarantineRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QuarantineRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return QuarantineRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_quarantine_request_code(code: str) -> str:
    """Puts a quarantine request code in its canonical QR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QR-"):
        return clean
    return f"QR-{clean.replace(' ', '-')}"


def quarantine_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def quarantine_request_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_capped_profile_cycles_for_request(items: list[CappedProfileCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_quarantine_requests_from_cycle(items: list[CappedProfileCycle]) -> list[QuarantineRequest]:
    out: list[QuarantineRequest] = []
    for item in items:
        derived = new_quarantine_request(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_quarantine_request(item: QuarantineRequest) -> float:
    return capped_profile_cycle_weight(5, True)
