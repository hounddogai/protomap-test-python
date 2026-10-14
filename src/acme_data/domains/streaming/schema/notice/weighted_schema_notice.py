"""Weighted schema notices: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedSchemaNoticeStatus(StrEnum):
    """Where a weighted schema notice is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedSchemaNotice:
    """A weighted schema notice as the schema team keeps it."""

    code: str
    label: str
    limit: int
    row_count: int
    drift: float
    null_ratio: float
    archived: bool
    pinned: bool
    schema_version: int
    status: WeightedSchemaNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedSchemaNoticeStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedSchemaNoticeStatus) -> bool:
        match self.status:
            case WeightedSchemaNoticeStatus.CREATED:
                return next_ == WeightedSchemaNoticeStatus.VALIDATED or next_ == WeightedSchemaNoticeStatus.PUBLISHED
            case WeightedSchemaNoticeStatus.VALIDATED:
                match next_:
                    case WeightedSchemaNoticeStatus.PUBLISHED | WeightedSchemaNoticeStatus.RETIRED:
                        return True
                return False
            case WeightedSchemaNoticeStatus.PUBLISHED:
                return next_ == WeightedSchemaNoticeStatus.RETIRED
        return False

    def move_to(self, next_: WeightedSchemaNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted schema notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_exposure(self) -> float:
        return round(self.null_ratio - float(self.limit), 2)

    def copy(self) -> WeightedSchemaNotice:
        return WeightedSchemaNotice(
            code=self.code,
            label=self.label,
            limit=self.limit,
            row_count=self.row_count,
            drift=self.drift,
            null_ratio=self.null_ratio,
            archived=self.archived,
            pinned=self.pinned,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_schema_notice(code: str, label: str) -> WeightedSchemaNotice:
    """Starts a weighted schema notice in status created."""
    return WeightedSchemaNotice(
        code=code,
        label=label,
        limit=0,
        row_count=0,
        drift=0.0,
        null_ratio=0.0,
        archived=False,
        pinned=False,
        schema_version=0,
        status=WeightedSchemaNoticeStatus.CREATED,
    )


class WeightedSchemaNoticeRule(Protocol):
    """A rule a weighted schema notice must pass. Check returns its problems, or none."""

    def check(self, item: WeightedSchemaNotice) -> list[str]: ...


@dataclass
class WeightedSchemaNoticeLabelLengthRule:
    max_length: int

    def check(self, item: WeightedSchemaNotice) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedSchemaNoticeArchivedGuardRule:
    limit: int

    def check(self, item: WeightedSchemaNotice) -> list[str]:
        if item.archived and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while archived"]
        return []


@dataclass
class WeightedSchemaNoticeLimitRangeRule:
    min: int
    max: int

    def check(self, item: WeightedSchemaNotice) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedSchemaNoticeRequiredCodeRule:
    message: str

    def check(self, item: WeightedSchemaNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedSchemaNoticeValidator:
    """Runs every rule of a weighted schema notice."""

    rules: list[WeightedSchemaNoticeRule]

    def validate(self, item: WeightedSchemaNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedSchemaNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedSchemaNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_schema_notice_validator() -> WeightedSchemaNoticeValidator:
    return WeightedSchemaNoticeValidator(
        rules=[WeightedSchemaNoticeLabelLengthRule(max_length=120), WeightedSchemaNoticeArchivedGuardRule(limit=3600), WeightedSchemaNoticeLimitRangeRule(min=16, max=80), WeightedSchemaNoticeRequiredCodeRule(message="weighted schema notice needs an entry")],
    )


class WeightedSchemaNoticeStore(Protocol):
    """Keeps weighted schema notices by code."""

    def find(self, code: str) -> WeightedSchemaNotice | None: ...

    def save(self, item: WeightedSchemaNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedSchemaNotice]: ...


@dataclass
class MemoryWeightedSchemaNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedSchemaNotice]
    order: list[str]

    def find(self, code: str) -> WeightedSchemaNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedSchemaNotice) -> None:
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

    def list(self) -> list[WeightedSchemaNotice]:
        out: list[WeightedSchemaNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_schema_notice_store() -> WeightedSchemaNoticeStore:
    return MemoryWeightedSchemaNoticeStore(items={}, order=[])


@dataclass
class CachedWeightedSchemaNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedSchemaNoticeStore
    entries: dict[str, WeightedSchemaNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedSchemaNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedSchemaNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedSchemaNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedSchemaNotice]:
        return self.inner.list()


def new_cached_weighted_schema_notice_store(
    inner: MemoryWeightedSchemaNoticeStore,
    ttl: int,
    clock: Clock,
) -> WeightedSchemaNoticeStore:
    return CachedWeightedSchemaNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedSchemaNoticeQuery:
    """Selects weighted schema notices. Empty fields match all."""

    label: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedSchemaNotice) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedSchemaNotice]) -> list[WeightedSchemaNotice]:
        matched: list[WeightedSchemaNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_schema_notices(
    store: WeightedSchemaNoticeStore,
    query: WeightedSchemaNoticeQuery,
) -> list[WeightedSchemaNotice]:
    return query.apply(store.list())


@dataclass
class WeightedSchemaNoticeView:
    """How screens and exports show a weighted schema notice."""

    code: str
    label: str
    limit: str
    row_count: str
    drift: str
    null_ratio: str
    archived_text: str
    pinned: str
    schema_version: str
    status_label: str


def to_weighted_schema_notice_view(item: WeightedSchemaNotice) -> WeightedSchemaNoticeView:
    return WeightedSchemaNoticeView(
        code=item.code,
        label=item.label,
        limit=str(item.limit),
        row_count=str(item.row_count),
        drift=format(item.drift, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        archived_text=f"{item.archived}",
        pinned=f"{item.pinned}",
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_schema_notice_views(items: list[WeightedSchemaNotice]) -> list[WeightedSchemaNoticeView]:
    views: list[WeightedSchemaNoticeView] = []
    for item in items:
        views.append(to_weighted_schema_notice_view(item))
    return views


def sum_weighted_schema_notice_view(view: WeightedSchemaNoticeView) -> float:
    parsed_limit = int(view.limit)
    parsed_row_count = int(view.row_count)
    parsed_drift = float(view.drift)
    return float(parsed_limit) + float(parsed_row_count) + parsed_drift


@dataclass
class WeightedSchemaNoticeReport:
    """Totals of weighted schema notices by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_weighted_schema_notice_report(
    title: str,
    items: list[WeightedSchemaNotice],
    clock: Clock,
) -> WeightedSchemaNoticeReport:
    groups: dict[str, list[WeightedSchemaNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedSchemaNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return WeightedSchemaNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedSchemaNoticeCoordinator:
    """Moves weighted schema notices through their life cycle and keeps a journal of what it did."""

    store: WeightedSchemaNoticeStore
    validator: WeightedSchemaNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted schema notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedSchemaNoticeStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted schema notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedSchemaNoticeStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_schema_notice_coordinator(
    store: WeightedSchemaNoticeStore,
    clock: Clock,
) -> WeightedSchemaNoticeCoordinator:
    return WeightedSchemaNoticeCoordinator(
        store=store,
        validator=default_weighted_schema_notice_validator(),
        clock=clock,
        journal=[],
    )


def weighted_schema_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23355.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23355.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_weighted_schema_notice(score: float) -> str:
    """Names the band a weighted schema notice score falls in."""
    if score < 1.4:
        return "critical"
    if score < 19.8:
        return "low"
    return "watch"


def weighted_schema_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_schema_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
