"""Audit segments: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AuditSegmentStatus(StrEnum):
    """Where a audit segment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AuditSegment:
    """A audit segment. Its code is unique within a tenant."""

    code: str
    name: str
    ceiling: float
    category: str
    summary: str
    owner_team: str
    floor_value: float
    currency: str
    sample_rate: float
    watermark: int
    pinned: bool
    status: AuditSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditSegmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AuditSegmentStatus) -> bool:
        match self.status:
            case AuditSegmentStatus.REQUESTED:
                match next_:
                    case AuditSegmentStatus.REVOKED:
                        return True
                return False
            case AuditSegmentStatus.GRANTED:
                return next_ == AuditSegmentStatus.REVOKED
            case AuditSegmentStatus.REVOKED:
                match next_:
                    case AuditSegmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AuditSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_total(self) -> float:
        return round(self.sample_rate * float(self.watermark), 2)

    def copy(self) -> AuditSegment:
        return AuditSegment(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            category=self.category,
            summary=self.summary,
            owner_team=self.owner_team,
            floor_value=self.floor_value,
            currency=self.currency,
            sample_rate=self.sample_rate,
            watermark=self.watermark,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_audit_segment(code: str, name: str) -> AuditSegment:
    """Starts a audit segment in status requested."""
    return AuditSegment(
        code=code,
        name=name,
        ceiling=0.0,
        category="",
        summary="",
        owner_team="",
        floor_value=0.0,
        currency="",
        sample_rate=0.0,
        watermark=0,
        pinned=False,
        status=AuditSegmentStatus.REQUESTED,
    )


class AuditSegmentRule(Protocol):
    """A rule a audit segment must pass. Check returns its problems, or none."""

    def check(self, item: AuditSegment) -> list[str]: ...


@dataclass
class AuditSegmentRequiredCodeRule:
    message: str

    def check(self, item: AuditSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditSegmentCodePrefixRule:
    prefix: str

    def check(self, item: AuditSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AuditSegmentSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: AuditSegment) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditSegmentRequiredSummaryRule:
    message: str

    def check(self, item: AuditSegment) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditSegmentRequiredNameRule:
    message: str

    def check(self, item: AuditSegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditSegmentPinnedGuardRule:
    limit: float

    def check(self, item: AuditSegment) -> list[str]:
        if item.pinned and item.ceiling > self.limit:
            return [f"ceiling {item.ceiling} exceeds {self.limit} while pinned"]
        return []


@dataclass
class AuditSegmentValidator:
    """Runs every rule of a audit segment."""

    rules: list[AuditSegmentRule]

    def validate(self, item: AuditSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_segment_validator() -> AuditSegmentValidator:
    return AuditSegmentValidator(
        rules=[AuditSegmentRequiredCodeRule(message="audit segment needs an entry"), AuditSegmentCodePrefixRule(prefix="ACM"), AuditSegmentSampleRateRangeRule(min=5.4, max=4066.6), AuditSegmentRequiredSummaryRule(message="audit segment needs this field"), AuditSegmentRequiredNameRule(message="audit segment needs a value"), AuditSegmentPinnedGuardRule(limit=1.5)],
    )


class AuditSegmentStore(Protocol):
    """Keeps audit segments by code."""

    def find(self, code: str) -> AuditSegment | None: ...

    def save(self, item: AuditSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditSegment]: ...


@dataclass
class MemoryAuditSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditSegment]
    order: list[str]

    def find(self, code: str) -> AuditSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditSegment) -> None:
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

    def list(self) -> list[AuditSegment]:
        out: list[AuditSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_segment_store() -> AuditSegmentStore:
    return MemoryAuditSegmentStore(items={}, order=[])


@dataclass
class CachedAuditSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditSegmentStore
    entries: dict[str, AuditSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditSegment]:
        return self.inner.list()


def new_cached_audit_segment_store(inner: MemoryAuditSegmentStore, ttl: int, clock: Clock) -> AuditSegmentStore:
    return CachedAuditSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditSegmentQuery:
    """Selects audit segments. Empty fields match all."""

    category: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: AuditSegment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditSegment]) -> list[AuditSegment]:
        matched: list[AuditSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_segments(store: AuditSegmentStore, query: AuditSegmentQuery) -> list[AuditSegment]:
    return query.apply(store.list())


@dataclass
class AuditSegmentView:
    """How screens and exports show a audit segment."""

    code: str
    name_text: str
    ceiling: str
    category: str
    summary: str
    owner_team: str
    floor_value: str
    currency: str
    sample_rate_text: str
    watermark: str
    pinned: str
    status_label: str


def to_audit_segment_view(item: AuditSegment) -> AuditSegmentView:
    return AuditSegmentView(
        code=item.code,
        name_text=truncate(item.name, 120),
        ceiling=format(item.ceiling, ".2f"),
        category=item.category,
        summary=item.summary,
        owner_team=item.owner_team,
        floor_value=format(item.floor_value, ".2f"),
        currency=item.currency,
        sample_rate_text=format(item.sample_rate, ".2f"),
        watermark=str(item.watermark),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_audit_segment_views(items: list[AuditSegment]) -> list[AuditSegmentView]:
    views: list[AuditSegmentView] = []
    for item in items:
        views.append(to_audit_segment_view(item))
    return views


def sum_audit_segment_view(view: AuditSegmentView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_floor_value = float(view.floor_value)
    parsed_sample_rate = float(view.sample_rate_text)
    return parsed_ceiling + parsed_floor_value + parsed_sample_rate


@dataclass
class AuditSegmentReport:
    """Totals of audit segments by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_audit_segment_report(title: str, items: list[AuditSegment], clock: Clock) -> AuditSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return AuditSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def audit_segment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def audit_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56455.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56455.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_audit_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def audit_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.13
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
