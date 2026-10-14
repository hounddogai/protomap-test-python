"""Parameter drafts: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ParameterDraftStatus(StrEnum):
    """Where a parameter draft is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ParameterDraft:
    """One parameter draft, with what the planners need to act on it."""

    code: str
    title: str
    budget: float
    region: str
    channel: str
    quantity: int
    freshness_hours: int
    timezone: str
    starts_at: int
    batch_size: int
    accuracy: float
    status: ParameterDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterDraftStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ParameterDraftStatus) -> bool:
        match self.status:
            case ParameterDraftStatus.IDLE:
                return next_ == ParameterDraftStatus.READY or next_ == ParameterDraftStatus.DRAINING
            case ParameterDraftStatus.WARMING:
                match next_:
                    case ParameterDraftStatus.READY | ParameterDraftStatus.DRAINING:
                        return True
                return False
            case ParameterDraftStatus.READY:
                return next_ == ParameterDraftStatus.DRAINING or next_ == ParameterDraftStatus.STOPPED
            case ParameterDraftStatus.DRAINING:
                match next_:
                    case ParameterDraftStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ParameterDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_total(self) -> float:
        return round(float(self.quantity) * float(self.batch_size), 2)

    def copy(self) -> ParameterDraft:
        return ParameterDraft(
            code=self.code,
            title=self.title,
            budget=self.budget,
            region=self.region,
            channel=self.channel,
            quantity=self.quantity,
            freshness_hours=self.freshness_hours,
            timezone=self.timezone,
            starts_at=self.starts_at,
            batch_size=self.batch_size,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_parameter_draft(code: str, title: str) -> ParameterDraft:
    """Starts a parameter draft in status idle."""
    return ParameterDraft(
        code=code,
        title=title,
        budget=0.0,
        region="",
        channel="",
        quantity=0,
        freshness_hours=0,
        timezone="",
        starts_at=0,
        batch_size=0,
        accuracy=0.0,
        status=ParameterDraftStatus.IDLE,
    )


class ParameterDraftRule(Protocol):
    """A rule a parameter draft must pass. Check returns its problems, or none."""

    def check(self, item: ParameterDraft) -> list[str]: ...


@dataclass
class ParameterDraftCodeLengthRule:
    max_length: int

    def check(self, item: ParameterDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterDraftRequiredTitleRule:
    message: str

    def check(self, item: ParameterDraft) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterDraftBudgetRangeRule:
    min: float
    max: float

    def check(self, item: ParameterDraft) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class ParameterDraftValidator:
    """Runs every rule of a parameter draft."""

    rules: list[ParameterDraftRule]

    def validate(self, item: ParameterDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ParameterDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_draft_validator() -> ParameterDraftValidator:
    return ParameterDraftValidator(
        rules=[ParameterDraftCodeLengthRule(max_length=32), ParameterDraftRequiredTitleRule(message="parameter draft needs an entry"), ParameterDraftBudgetRangeRule(min=0.0, max=2308.4)],
    )


class ParameterDraftStore(Protocol):
    """Keeps parameter drafts by code."""

    def find(self, code: str) -> ParameterDraft | None: ...

    def save(self, item: ParameterDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterDraft]: ...


@dataclass
class MemoryParameterDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterDraft]
    order: list[str]

    def find(self, code: str) -> ParameterDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterDraft) -> None:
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

    def list(self) -> list[ParameterDraft]:
        out: list[ParameterDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_draft_store() -> ParameterDraftStore:
    return MemoryParameterDraftStore(items={}, order=[])


@dataclass
class CachedParameterDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterDraftStore
    entries: dict[str, ParameterDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterDraft]:
        return self.inner.list()


def new_cached_parameter_draft_store(
    inner: MemoryParameterDraftStore,
    ttl: int,
    clock: Clock,
) -> ParameterDraftStore:
    return CachedParameterDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterDraftQuery:
    """Selects parameter drafts. Empty fields match all."""

    region: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterDraft) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterDraft]) -> list[ParameterDraft]:
        matched: list[ParameterDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_drafts(store: ParameterDraftStore, query: ParameterDraftQuery) -> list[ParameterDraft]:
    return query.apply(store.list())


@dataclass
class ParameterDraftView:
    """How screens and exports show a parameter draft."""

    code: str
    title: str
    budget: str
    region: str
    channel: str
    quantity: str
    freshness_hours: str
    timezone: str
    starts_at: str
    batch_size: str
    accuracy: str
    status_label: str


def to_parameter_draft_view(item: ParameterDraft) -> ParameterDraftView:
    return ParameterDraftView(
        code=item.code,
        title=item.title,
        budget=format(item.budget, ".2f"),
        region=truncate(item.region, 120),
        channel=truncate(item.channel, 64),
        quantity=str(item.quantity),
        freshness_hours=str(item.freshness_hours),
        timezone=item.timezone,
        starts_at=str(item.starts_at),
        batch_size=str(item.batch_size),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_draft_views(items: list[ParameterDraft]) -> list[ParameterDraftView]:
    views: list[ParameterDraftView] = []
    for item in items:
        views.append(to_parameter_draft_view(item))
    return views


def sum_parameter_draft_view(view: ParameterDraftView) -> float:
    parsed_budget = float(view.budget)
    parsed_quantity = int(view.quantity)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_budget + float(parsed_quantity) + float(parsed_freshness_hours)


@dataclass
class ParameterDraftReport:
    """Totals of parameter drafts by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_parameter_draft_report(title: str, items: list[ParameterDraft], clock: Clock) -> ParameterDraftReport:
    groups: dict[str, list[ParameterDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ParameterDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return ParameterDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def parameter_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11160.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11160.0:
            break
        spent += amount
        accepted += 1
    return accepted


def parameter_draft_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_parameter_draft(score: float) -> str:
    """Names the band a parameter draft score falls in."""
    if score < 13.0:
        return "elevated"
    if score < 89.3:
        return "watch"
    return "critical"


def merge_parameter_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
