"""Partition plan segments: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PartitionPlanSegmentStatus(StrEnum):
    """Where a partition plan segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PartitionPlanSegment:
    """One partition plan segment, with what the planners need to act on it."""

    code: str
    title: str
    locale: str
    cost: float
    watermark: int
    limit: int
    description: str
    rate: float
    batch_size: int
    unit: str
    feature_name: str
    status: PartitionPlanSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanSegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanSegmentStatus) -> bool:
        match self.status:
            case PartitionPlanSegmentStatus.OPEN:
                return next_ == PartitionPlanSegmentStatus.RESOLVED or next_ == PartitionPlanSegmentStatus.ARCHIVED
            case PartitionPlanSegmentStatus.IN_REVIEW:
                return next_ == PartitionPlanSegmentStatus.REOPENED or next_ == PartitionPlanSegmentStatus.ARCHIVED
            case PartitionPlanSegmentStatus.RESOLVED:
                match next_:
                    case PartitionPlanSegmentStatus.REOPENED:
                        return True
                return False
            case PartitionPlanSegmentStatus.REOPENED:
                return next_ == PartitionPlanSegmentStatus.ARCHIVED
        return False

    def move_to(self, next_: PartitionPlanSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'partition plan segment'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.watermark) + float(self.batch_size), 2)

    def copy(self) -> PartitionPlanSegment:
        return PartitionPlanSegment(
            code=self.code,
            title=self.title,
            locale=self.locale,
            cost=self.cost,
            watermark=self.watermark,
            limit=self.limit,
            description=self.description,
            rate=self.rate,
            batch_size=self.batch_size,
            unit=self.unit,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_partition_plan_segment(code: str, title: str) -> PartitionPlanSegment:
    """Starts a partition plan segment in status open."""
    return PartitionPlanSegment(
        code=code,
        title=title,
        locale="",
        cost=0.0,
        watermark=0,
        limit=0,
        description="",
        rate=0.0,
        batch_size=0,
        unit="",
        feature_name="",
        status=PartitionPlanSegmentStatus.OPEN,
    )


class PartitionPlanSegmentRule(Protocol):
    """A rule a partition plan segment must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanSegment) -> list[str]: ...


@dataclass
class PartitionPlanSegmentLimitRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanSegment) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanSegmentDescriptionLengthRule:
    max_length: int

    def check(self, item: PartitionPlanSegment) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanSegmentCodePrefixRule:
    prefix: str

    def check(self, item: PartitionPlanSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PartitionPlanSegmentRequiredDescriptionRule:
    message: str

    def check(self, item: PartitionPlanSegment) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanSegmentAllowedTitleRule:
    allowed: list[str]

    def check(self, item: PartitionPlanSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is duplicated"]
        return []


@dataclass
class PartitionPlanSegmentRequiredCodeRule:
    message: str

    def check(self, item: PartitionPlanSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanSegmentValidator:
    """Runs every rule of a partition plan segment."""

    rules: list[PartitionPlanSegmentRule]

    def validate(self, item: PartitionPlanSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_segment_validator() -> PartitionPlanSegmentValidator:
    return PartitionPlanSegmentValidator(
        rules=[PartitionPlanSegmentLimitRangeRule(min=16, max=255), PartitionPlanSegmentDescriptionLengthRule(max_length=120), PartitionPlanSegmentCodePrefixRule(prefix="X"), PartitionPlanSegmentRequiredDescriptionRule(message="partition plan segment needs a value"), PartitionPlanSegmentAllowedTitleRule(allowed=[]), PartitionPlanSegmentRequiredCodeRule(message="partition plan segment needs an entry")],
    )


class PartitionPlanSegmentStore(Protocol):
    """Keeps partition plan segments by code."""

    def find(self, code: str) -> PartitionPlanSegment | None: ...

    def save(self, item: PartitionPlanSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanSegment]: ...


@dataclass
class MemoryPartitionPlanSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanSegment]
    order: list[str]

    def find(self, code: str) -> PartitionPlanSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanSegment) -> None:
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

    def list(self) -> list[PartitionPlanSegment]:
        out: list[PartitionPlanSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_segment_store() -> PartitionPlanSegmentStore:
    return MemoryPartitionPlanSegmentStore(items={}, order=[])


@dataclass
class CachedPartitionPlanSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanSegmentStore
    entries: dict[str, PartitionPlanSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanSegment]:
        return self.inner.list()


def new_cached_partition_plan_segment_store(
    inner: MemoryPartitionPlanSegmentStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanSegmentStore:
    return CachedPartitionPlanSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanSegmentQuery:
    """Selects partition plan segments. Empty fields match all."""

    locale: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanSegment) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanSegment]) -> list[PartitionPlanSegment]:
        matched: list[PartitionPlanSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_segments(
    store: PartitionPlanSegmentStore,
    query: PartitionPlanSegmentQuery,
) -> list[PartitionPlanSegment]:
    return query.apply(store.list())


@dataclass
class PartitionPlanSegmentView:
    """How screens and exports show a partition plan segment."""

    code: str
    title: str
    locale: str
    cost_text: str
    watermark_text: str
    limit_text: str
    description: str
    rate_text: str
    batch_size: str
    unit_text: str
    feature_name: str
    status_label: str


def to_partition_plan_segment_view(item: PartitionPlanSegment) -> PartitionPlanSegmentView:
    return PartitionPlanSegmentView(
        code=item.code,
        title=item.title,
        locale=item.locale,
        cost_text=format(item.cost, ".2f"),
        watermark_text=str(item.watermark),
        limit_text=str(item.limit),
        description=item.description,
        rate_text=format(item.rate, ".2f"),
        batch_size=str(item.batch_size),
        unit_text=item.unit,
        feature_name=truncate(item.feature_name, 80),
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_segment_views(items: list[PartitionPlanSegment]) -> list[PartitionPlanSegmentView]:
    views: list[PartitionPlanSegmentView] = []
    for item in items:
        views.append(to_partition_plan_segment_view(item))
    return views


def sum_partition_plan_segment_view(view: PartitionPlanSegmentView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_watermark = int(view.watermark_text)
    parsed_limit = int(view.limit_text)
    return parsed_cost + float(parsed_watermark) + float(parsed_limit)


@dataclass
class PartitionPlanSegmentReport:
    """Totals of partition plan segments by locale."""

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


def build_partition_plan_segment_report(
    title: str,
    items: list[PartitionPlanSegment],
    clock: Clock,
) -> PartitionPlanSegmentReport:
    groups: dict[str, list[PartitionPlanSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PartitionPlanSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return PartitionPlanSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_partition_plan_segment_code(code: str) -> str:
    """Puts a partition plan segment code in its canonical PPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPS-"):
        return clean
    return f"PPS-{clean.replace(' ', '-')}"


def partition_plan_segment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
