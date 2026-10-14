"""Lenient connector notices: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientConnectorNoticeStatus(StrEnum):
    """Where a lenient connector notice is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientConnectorNotice:
    """A lenient connector notice. Its code is unique within a tenant."""

    code: str
    label: str
    ratio: float
    cost: float
    maximum: float
    threshold: float
    description: str
    feature_name: str
    unit: str
    archived: bool
    batch_size: int
    status: LenientConnectorNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientConnectorNoticeStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientConnectorNoticeStatus) -> bool:
        match self.status:
            case LenientConnectorNoticeStatus.DRAFT:
                match next_:
                    case LenientConnectorNoticeStatus.PENDING | LenientConnectorNoticeStatus.SUSPENDED:
                        return True
                return False
            case LenientConnectorNoticeStatus.PENDING:
                return next_ == LenientConnectorNoticeStatus.ACTIVE or next_ == LenientConnectorNoticeStatus.CLOSED
            case LenientConnectorNoticeStatus.ACTIVE:
                return next_ == LenientConnectorNoticeStatus.SUSPENDED or next_ == LenientConnectorNoticeStatus.CLOSED
            case LenientConnectorNoticeStatus.SUSPENDED:
                match next_:
                    case LenientConnectorNoticeStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientConnectorNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient connector notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_load(self) -> float:
        return round(self.cost * float(self.batch_size), 2)

    def copy(self) -> LenientConnectorNotice:
        return LenientConnectorNotice(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            cost=self.cost,
            maximum=self.maximum,
            threshold=self.threshold,
            description=self.description,
            feature_name=self.feature_name,
            unit=self.unit,
            archived=self.archived,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_lenient_connector_notice(code: str, label: str) -> LenientConnectorNotice:
    """Starts a lenient connector notice in status draft."""
    return LenientConnectorNotice(
        code=code,
        label=label,
        ratio=0.0,
        cost=0.0,
        maximum=0.0,
        threshold=0.0,
        description="",
        feature_name="",
        unit="",
        archived=False,
        batch_size=0,
        status=LenientConnectorNoticeStatus.DRAFT,
    )


class LenientConnectorNoticeRule(Protocol):
    """A rule a lenient connector notice must pass. Check returns its problems, or none."""

    def check(self, item: LenientConnectorNotice) -> list[str]: ...


@dataclass
class LenientConnectorNoticeRequiredLabelRule:
    message: str

    def check(self, item: LenientConnectorNotice) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientConnectorNoticeCostRangeRule:
    min: float
    max: float

    def check(self, item: LenientConnectorNotice) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientConnectorNoticeRequiredFeatureNameRule:
    message: str

    def check(self, item: LenientConnectorNotice) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientConnectorNoticeValidator:
    """Runs every rule of a lenient connector notice."""

    rules: list[LenientConnectorNoticeRule]

    def validate(self, item: LenientConnectorNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientConnectorNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientConnectorNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_connector_notice_validator() -> LenientConnectorNoticeValidator:
    return LenientConnectorNoticeValidator(
        rules=[LenientConnectorNoticeRequiredLabelRule(message="lenient connector notice needs this field"), LenientConnectorNoticeCostRangeRule(min=1.3, max=3783.0), LenientConnectorNoticeRequiredFeatureNameRule(message="lenient connector notice needs a value")],
    )


class LenientConnectorNoticeStore(Protocol):
    """Keeps lenient connector notices by code."""

    def find(self, code: str) -> LenientConnectorNotice | None: ...

    def save(self, item: LenientConnectorNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientConnectorNotice]: ...


@dataclass
class MemoryLenientConnectorNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientConnectorNotice]
    order: list[str]

    def find(self, code: str) -> LenientConnectorNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientConnectorNotice) -> None:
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

    def list(self) -> list[LenientConnectorNotice]:
        out: list[LenientConnectorNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_connector_notice_store() -> LenientConnectorNoticeStore:
    return MemoryLenientConnectorNoticeStore(items={}, order=[])


@dataclass
class CachedLenientConnectorNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientConnectorNoticeStore
    entries: dict[str, LenientConnectorNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientConnectorNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientConnectorNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientConnectorNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientConnectorNotice]:
        return self.inner.list()


def new_cached_lenient_connector_notice_store(
    inner: MemoryLenientConnectorNoticeStore,
    ttl: int,
    clock: Clock,
) -> LenientConnectorNoticeStore:
    return CachedLenientConnectorNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientConnectorNoticeQuery:
    """Selects lenient connector notices. Empty fields match all."""

    unit: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientConnectorNotice) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientConnectorNotice]) -> list[LenientConnectorNotice]:
        matched: list[LenientConnectorNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_connector_notices(
    store: LenientConnectorNoticeStore,
    query: LenientConnectorNoticeQuery,
) -> list[LenientConnectorNotice]:
    return query.apply(store.list())


@dataclass
class LenientConnectorNoticeReport:
    """Totals of lenient connector notices by unit."""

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


def build_lenient_connector_notice_report(
    title: str,
    items: list[LenientConnectorNotice],
    clock: Clock,
) -> LenientConnectorNoticeReport:
    groups: dict[str, list[LenientConnectorNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientConnectorNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return LenientConnectorNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_connector_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_connector_notice_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
