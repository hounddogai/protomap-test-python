"""Schema drafts: the record, its validation rules, stores, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.segment.topic_reservation import TopicReservation
from acme_data.domains.streaming.topic.segment.topic_segment import classify_topic_segment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SchemaDraftStatus(StrEnum):
    """Where a schema draft is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SchemaDraft:
    """A schema draft. Its code is unique within a tenant."""

    code: str
    name: str
    reviewer: str
    discount: float
    archived: bool
    starts_at: int
    unit: str
    schema_version: int
    status: SchemaDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaDraftStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SchemaDraftStatus) -> bool:
        match self.status:
            case SchemaDraftStatus.CREATED:
                match next_:
                    case SchemaDraftStatus.VALIDATED | SchemaDraftStatus.PUBLISHED:
                        return True
                return False
            case SchemaDraftStatus.VALIDATED:
                match next_:
                    case SchemaDraftStatus.PUBLISHED | SchemaDraftStatus.RETIRED:
                        return True
                return False
            case SchemaDraftStatus.PUBLISHED:
                match next_:
                    case SchemaDraftStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SchemaDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_exposure(self) -> float:
        return round(self.discount * float(self.schema_version), 2)

    def copy(self) -> SchemaDraft:
        return SchemaDraft(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            discount=self.discount,
            archived=self.archived,
            starts_at=self.starts_at,
            unit=self.unit,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_schema_draft(code: str, name: str) -> SchemaDraft:
    """Starts a schema draft in status created."""
    return SchemaDraft(
        code=code,
        name=name,
        reviewer="",
        discount=0.0,
        archived=False,
        starts_at=0,
        unit="",
        schema_version=0,
        status=SchemaDraftStatus.CREATED,
    )


class SchemaDraftRule(Protocol):
    """A rule a schema draft must pass. Check returns its problems, or none."""

    def check(self, item: SchemaDraft) -> list[str]: ...


@dataclass
class SchemaDraftRequiredUnitRule:
    message: str

    def check(self, item: SchemaDraft) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaDraftArchivedGuardRule:
    limit: float

    def check(self, item: SchemaDraft) -> list[str]:
        if item.archived and item.discount > self.limit:
            return [f"discount {item.discount} exceeds {self.limit} while archived"]
        return []


@dataclass
class SchemaDraftRequiredNameRule:
    message: str

    def check(self, item: SchemaDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaDraftRequiredReviewerRule:
    message: str

    def check(self, item: SchemaDraft) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaDraftRequiredCodeRule:
    message: str

    def check(self, item: SchemaDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaDraftNameLengthRule:
    max_length: int

    def check(self, item: SchemaDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaDraftValidator:
    """Runs every rule of a schema draft."""

    rules: list[SchemaDraftRule]

    def validate(self, item: SchemaDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_draft_validator() -> SchemaDraftValidator:
    return SchemaDraftValidator(
        rules=[SchemaDraftRequiredUnitRule(message="schema draft needs an entry"), SchemaDraftArchivedGuardRule(limit=8.5), SchemaDraftRequiredNameRule(message="schema draft needs a value"), SchemaDraftRequiredReviewerRule(message="schema draft needs an entry"), SchemaDraftRequiredCodeRule(message="schema draft needs this field"), SchemaDraftNameLengthRule(max_length=1000)],
    )


class SchemaDraftStore(Protocol):
    """Keeps schema drafts by code."""

    def find(self, code: str) -> SchemaDraft | None: ...

    def save(self, item: SchemaDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaDraft]: ...


@dataclass
class MemorySchemaDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaDraft]
    order: list[str]

    def find(self, code: str) -> SchemaDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaDraft) -> None:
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

    def list(self) -> list[SchemaDraft]:
        out: list[SchemaDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_draft_store() -> SchemaDraftStore:
    return MemorySchemaDraftStore(items={}, order=[])


@dataclass
class CachedSchemaDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaDraftStore
    entries: dict[str, SchemaDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaDraft]:
        return self.inner.list()


def new_cached_schema_draft_store(inner: MemorySchemaDraftStore, ttl: int, clock: Clock) -> SchemaDraftStore:
    return CachedSchemaDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaDraftQuery:
    """Selects schema drafts. Empty fields match all."""

    unit: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaDraft) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaDraft]) -> list[SchemaDraft]:
        matched: list[SchemaDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_drafts(store: SchemaDraftStore, query: SchemaDraftQuery) -> list[SchemaDraft]:
    return query.apply(store.list())


class SchemaDraftModifier(Protocol):
    """One step of the schema draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaDraft, value: float) -> float: ...


@dataclass
class TieredSchemaDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSchemaDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SchemaDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentSchemaDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SchemaDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SchemaDraftStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: SchemaDraft, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class CapSchemaDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SchemaDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SchemaDraftEngine:
    """Runs the schema draft steps in order and keeps a trace of each."""

    steps: list[SchemaDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SchemaDraft) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SchemaDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_schema_draft_engine() -> SchemaDraftEngine:
    return SchemaDraftEngine(
        steps=[TieredSchemaDraftAdjuster(bounds=[2567.0, 4120.0], rates=[0.87, 1.04]), RoundingSchemaDraftAdjuster(step=1.0), PercentSchemaDraftAdjuster(percent=15.6), SchemaDraftStartsAtOffsetAdjuster(weight=0.89), CapSchemaDraftAdjuster(cap=49767.0)],
        trace=[],
        floor=2.2,
        ceiling=82922.5,
    )


@dataclass
class SchemaDraftView:
    """How screens and exports show a schema draft."""

    code: str
    name: str
    reviewer: str
    discount: str
    archived: str
    starts_at_text: str
    unit: str
    schema_version_text: str
    status_label: str


def to_schema_draft_view(item: SchemaDraft) -> SchemaDraftView:
    return SchemaDraftView(
        code=item.code,
        name=item.name,
        reviewer=item.reviewer,
        discount=format(item.discount, ".2f"),
        archived=f"{item.archived}",
        starts_at_text=str(item.starts_at),
        unit=item.unit,
        schema_version_text=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_schema_draft_views(items: list[SchemaDraft]) -> list[SchemaDraftView]:
    views: list[SchemaDraftView] = []
    for item in items:
        views.append(to_schema_draft_view(item))
    return views


def sum_schema_draft_view(view: SchemaDraftView) -> float:
    parsed_discount = float(view.discount)
    parsed_starts_at = int(view.starts_at_text)
    parsed_schema_version = int(view.schema_version_text)
    return parsed_discount + float(parsed_starts_at) + float(parsed_schema_version)


@dataclass
class SchemaDraftReport:
    """Totals of schema drafts by unit."""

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


def build_schema_draft_report(title: str, items: list[SchemaDraft], clock: Clock) -> SchemaDraftReport:
    groups: dict[str, list[SchemaDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SchemaDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return SchemaDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def schema_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88347.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88347.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_schema_draft(score: float) -> str:
    """Names the band a schema draft score falls in."""
    if score < 40.5:
        return "critical"
    if score < 52.4:
        return "minimal"
    if score < 92.0:
        return "ok"
    return "low"


def summarize_topic_reservations_for_draft(items: list[TopicReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_schema_drafts_from_reservation(items: list[TopicReservation]) -> list[SchemaDraft]:
    out: list[SchemaDraft] = []
    for item in items:
        derived = new_schema_draft(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_schema_draft(item: SchemaDraft) -> str:
    return classify_topic_segment(item.projected_exposure())
