"""Legacy profile records: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyProfileRecordStatus(StrEnum):
    """Where a legacy profile record is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyProfileRecord:
    """The record of a legacy profile record and its current status."""

    code: str
    title: str
    cost: float
    retries: int
    model_id: str
    expires_at: int
    reviewer: str
    category: str
    margin: float
    revision: int
    timezone: str
    status: LegacyProfileRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyProfileRecordStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyProfileRecordStatus) -> bool:
        match self.status:
            case LegacyProfileRecordStatus.PROPOSED:
                return next_ == LegacyProfileRecordStatus.APPROVED or next_ == LegacyProfileRecordStatus.WITHDRAWN
            case LegacyProfileRecordStatus.APPROVED:
                match next_:
                    case LegacyProfileRecordStatus.REJECTED | LegacyProfileRecordStatus.WITHDRAWN:
                        return True
                return False
            case LegacyProfileRecordStatus.REJECTED:
                match next_:
                    case LegacyProfileRecordStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyProfileRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy profile record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_total(self) -> float:
        return round(self.cost * float(self.expires_at), 2)

    def copy(self) -> LegacyProfileRecord:
        return LegacyProfileRecord(
            code=self.code,
            title=self.title,
            cost=self.cost,
            retries=self.retries,
            model_id=self.model_id,
            expires_at=self.expires_at,
            reviewer=self.reviewer,
            category=self.category,
            margin=self.margin,
            revision=self.revision,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_legacy_profile_record(code: str, title: str) -> LegacyProfileRecord:
    """Starts a legacy profile record in status proposed."""
    return LegacyProfileRecord(
        code=code,
        title=title,
        cost=0.0,
        retries=0,
        model_id="",
        expires_at=0,
        reviewer="",
        category="",
        margin=0.0,
        revision=0,
        timezone="",
        status=LegacyProfileRecordStatus.PROPOSED,
    )


class LegacyProfileRecordRule(Protocol):
    """A rule a legacy profile record must pass. Check returns its problems, or none."""

    def check(self, item: LegacyProfileRecord) -> list[str]: ...


@dataclass
class LegacyProfileRecordMarginRangeRule:
    min: float
    max: float

    def check(self, item: LegacyProfileRecord) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class LegacyProfileRecordCodePrefixRule:
    prefix: str

    def check(self, item: LegacyProfileRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyProfileRecordModelIdLengthRule:
    max_length: int

    def check(self, item: LegacyProfileRecord) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyProfileRecordRequiredCodeRule:
    message: str

    def check(self, item: LegacyProfileRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyProfileRecordValidator:
    """Runs every rule of a legacy profile record."""

    rules: list[LegacyProfileRecordRule]

    def validate(self, item: LegacyProfileRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyProfileRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyProfileRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_profile_record_validator() -> LegacyProfileRecordValidator:
    return LegacyProfileRecordValidator(
        rules=[LegacyProfileRecordMarginRangeRule(min=7.1, max=4961.1), LegacyProfileRecordCodePrefixRule(prefix="ACM"), LegacyProfileRecordModelIdLengthRule(max_length=16), LegacyProfileRecordRequiredCodeRule(message="legacy profile record needs a value")],
    )


class LegacyProfileRecordStore(Protocol):
    """Keeps legacy profile records by code."""

    def find(self, code: str) -> LegacyProfileRecord | None: ...

    def save(self, item: LegacyProfileRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyProfileRecord]: ...


@dataclass
class MemoryLegacyProfileRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyProfileRecord]
    order: list[str]

    def find(self, code: str) -> LegacyProfileRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyProfileRecord) -> None:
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

    def list(self) -> list[LegacyProfileRecord]:
        out: list[LegacyProfileRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_profile_record_store() -> LegacyProfileRecordStore:
    return MemoryLegacyProfileRecordStore(items={}, order=[])


@dataclass
class CachedLegacyProfileRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyProfileRecordStore
    entries: dict[str, LegacyProfileRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyProfileRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyProfileRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyProfileRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyProfileRecord]:
        return self.inner.list()


def new_cached_legacy_profile_record_store(
    inner: MemoryLegacyProfileRecordStore,
    ttl: int,
    clock: Clock,
) -> LegacyProfileRecordStore:
    return CachedLegacyProfileRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyProfileRecordQuery:
    """Selects legacy profile records. Empty fields match all."""

    category: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyProfileRecord) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyProfileRecord]) -> list[LegacyProfileRecord]:
        matched: list[LegacyProfileRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_profile_records(
    store: LegacyProfileRecordStore,
    query: LegacyProfileRecordQuery,
) -> list[LegacyProfileRecord]:
    return query.apply(store.list())


@dataclass
class LegacyProfileRecordView:
    """How screens and exports show a legacy profile record."""

    code: str
    title_text: str
    cost_text: str
    retries_text: str
    model_id: str
    expires_at_text: str
    reviewer_text: str
    category: str
    margin: str
    revision_text: str
    timezone: str
    status_label: str


def to_legacy_profile_record_view(item: LegacyProfileRecord) -> LegacyProfileRecordView:
    return LegacyProfileRecordView(
        code=item.code,
        title_text=item.title,
        cost_text=format(item.cost, ".2f"),
        retries_text=str(item.retries),
        model_id=item.model_id,
        expires_at_text=str(item.expires_at),
        reviewer_text=item.reviewer,
        category=item.category,
        margin=format(item.margin, ".2f"),
        revision_text=str(item.revision),
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_profile_record_views(items: list[LegacyProfileRecord]) -> list[LegacyProfileRecordView]:
    views: list[LegacyProfileRecordView] = []
    for item in items:
        views.append(to_legacy_profile_record_view(item))
    return views


def sum_legacy_profile_record_view(view: LegacyProfileRecordView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_retries = int(view.retries_text)
    parsed_expires_at = int(view.expires_at_text)
    return parsed_cost + float(parsed_retries) + float(parsed_expires_at)


@dataclass
class LegacyProfileRecordReport:
    """Totals of legacy profile records by category."""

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


def build_legacy_profile_record_report(
    title: str,
    items: list[LegacyProfileRecord],
    clock: Clock,
) -> LegacyProfileRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return LegacyProfileRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_legacy_profile_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_profile_record_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
