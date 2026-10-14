"""Tiered query plan groups: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredQueryPlanGroupStatus(StrEnum):
    """Where a tiered query plan group is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredQueryPlanGroup:
    """The record of a tiered query plan group and its current status."""

    code: str
    label: str
    summary: str
    minimum: float
    amount: float
    title: str
    notes: str
    attempts: int
    version: int
    status: TieredQueryPlanGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredQueryPlanGroupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredQueryPlanGroupStatus) -> bool:
        match self.status:
            case TieredQueryPlanGroupStatus.PLANNED:
                match next_:
                    case TieredQueryPlanGroupStatus.CANCELLED:
                        return True
                return False
            case TieredQueryPlanGroupStatus.SCHEDULED:
                return next_ == TieredQueryPlanGroupStatus.IN_PROGRESS
            case TieredQueryPlanGroupStatus.IN_PROGRESS:
                return next_ == TieredQueryPlanGroupStatus.COMPLETED
            case TieredQueryPlanGroupStatus.COMPLETED:
                return next_ == TieredQueryPlanGroupStatus.CANCELLED
        return False

    def move_to(self, next_: TieredQueryPlanGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered query plan group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_exposure(self) -> float:
        return round(float(self.version) + self.minimum, 2)

    def copy(self) -> TieredQueryPlanGroup:
        return TieredQueryPlanGroup(
            code=self.code,
            label=self.label,
            summary=self.summary,
            minimum=self.minimum,
            amount=self.amount,
            title=self.title,
            notes=self.notes,
            attempts=self.attempts,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_query_plan_group(code: str, label: str) -> TieredQueryPlanGroup:
    """Starts a tiered query plan group in status planned."""
    return TieredQueryPlanGroup(
        code=code,
        label=label,
        summary="",
        minimum=0.0,
        amount=0.0,
        title="",
        notes="",
        attempts=0,
        version=0,
        status=TieredQueryPlanGroupStatus.PLANNED,
    )


class TieredQueryPlanGroupRule(Protocol):
    """A rule a tiered query plan group must pass. Check returns its problems, or none."""

    def check(self, item: TieredQueryPlanGroup) -> list[str]: ...


@dataclass
class TieredQueryPlanGroupCodePrefixRule:
    prefix: str

    def check(self, item: TieredQueryPlanGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredQueryPlanGroupRequiredSummaryRule:
    message: str

    def check(self, item: TieredQueryPlanGroup) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredQueryPlanGroupTitleLengthRule:
    max_length: int

    def check(self, item: TieredQueryPlanGroup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredQueryPlanGroupRequiredLabelRule:
    message: str

    def check(self, item: TieredQueryPlanGroup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredQueryPlanGroupValidator:
    """Runs every rule of a tiered query plan group."""

    rules: list[TieredQueryPlanGroupRule]

    def validate(self, item: TieredQueryPlanGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredQueryPlanGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredQueryPlanGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_query_plan_group_validator() -> TieredQueryPlanGroupValidator:
    return TieredQueryPlanGroupValidator(
        rules=[TieredQueryPlanGroupCodePrefixRule(prefix="OPS"), TieredQueryPlanGroupRequiredSummaryRule(message="tiered query plan group needs a value"), TieredQueryPlanGroupTitleLengthRule(max_length=32), TieredQueryPlanGroupRequiredLabelRule(message="tiered query plan group needs a value")],
    )


class TieredQueryPlanGroupStore(Protocol):
    """Keeps tiered query plan groups by code."""

    def find(self, code: str) -> TieredQueryPlanGroup | None: ...

    def save(self, item: TieredQueryPlanGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredQueryPlanGroup]: ...


@dataclass
class MemoryTieredQueryPlanGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredQueryPlanGroup]
    order: list[str]

    def find(self, code: str) -> TieredQueryPlanGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredQueryPlanGroup) -> None:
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

    def list(self) -> list[TieredQueryPlanGroup]:
        out: list[TieredQueryPlanGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_query_plan_group_store() -> TieredQueryPlanGroupStore:
    return MemoryTieredQueryPlanGroupStore(items={}, order=[])


@dataclass
class CachedTieredQueryPlanGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredQueryPlanGroupStore
    entries: dict[str, TieredQueryPlanGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredQueryPlanGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredQueryPlanGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredQueryPlanGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredQueryPlanGroup]:
        return self.inner.list()


def new_cached_tiered_query_plan_group_store(
    inner: MemoryTieredQueryPlanGroupStore,
    ttl: int,
    clock: Clock,
) -> TieredQueryPlanGroupStore:
    return CachedTieredQueryPlanGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredQueryPlanGroupQuery:
    """Selects tiered query plan groups. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredQueryPlanGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredQueryPlanGroup]) -> list[TieredQueryPlanGroup]:
        matched: list[TieredQueryPlanGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_query_plan_groups(
    store: TieredQueryPlanGroupStore,
    query: TieredQueryPlanGroupQuery,
) -> list[TieredQueryPlanGroup]:
    return query.apply(store.list())


@dataclass
class TieredQueryPlanGroupView:
    """How screens and exports show a tiered query plan group."""

    code_text: str
    label: str
    summary: str
    minimum: str
    amount: str
    title_text: str
    notes_text: str
    attempts: str
    version: str
    status_label: str


def to_tiered_query_plan_group_view(item: TieredQueryPlanGroup) -> TieredQueryPlanGroupView:
    return TieredQueryPlanGroupView(
        code_text=item.code,
        label=item.label,
        summary=item.summary,
        minimum=format(item.minimum, ".2f"),
        amount=format(item.amount, ".2f"),
        title_text=truncate(item.title, 40),
        notes_text=item.notes,
        attempts=str(item.attempts),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_query_plan_group_views(items: list[TieredQueryPlanGroup]) -> list[TieredQueryPlanGroupView]:
    views: list[TieredQueryPlanGroupView] = []
    for item in items:
        views.append(to_tiered_query_plan_group_view(item))
    return views


def sum_tiered_query_plan_group_view(view: TieredQueryPlanGroupView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_amount = float(view.amount)
    parsed_attempts = int(view.attempts)
    return parsed_minimum + parsed_amount + float(parsed_attempts)


@dataclass
class TieredQueryPlanGroupReport:
    """Totals of tiered query plan groups by label."""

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


def build_tiered_query_plan_group_report(
    title: str,
    items: list[TieredQueryPlanGroup],
    clock: Clock,
) -> TieredQueryPlanGroupReport:
    groups: dict[str, list[TieredQueryPlanGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredQueryPlanGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return TieredQueryPlanGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_query_plan_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16455.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16455.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_tiered_query_plan_group(score: float) -> str:
    """Names the band a tiered query plan group score falls in."""
    if score < 4.8:
        return "medium"
    if score < 68.9:
        return "critical"
    if score < 84.2:
        return "ok"
    if score < 93.1:
        return "low"
    return "high"


def normalize_tiered_query_plan_group_code(code: str) -> str:
    """Puts a tiered query plan group code in its canonical TQPG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TQPG-"):
        return clean
    return f"TQPG-{clean.replace(' ', '-')}"


def tiered_query_plan_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
