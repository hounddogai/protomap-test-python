"""Dimension drafts: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DimensionDraftStatus(StrEnum):
    """Where a dimension draft is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DimensionDraft:
    """One dimension draft, with what the planners need to act on it."""

    code: str
    label: str
    name: str
    source: str
    owner_team: str
    approved: bool
    summary: str
    quantity: int
    status: DimensionDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionDraftStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DimensionDraftStatus) -> bool:
        match self.status:
            case DimensionDraftStatus.PLANNED:
                match next_:
                    case DimensionDraftStatus.IN_PROGRESS | DimensionDraftStatus.CANCELLED:
                        return True
                return False
            case DimensionDraftStatus.SCHEDULED:
                match next_:
                    case DimensionDraftStatus.COMPLETED | DimensionDraftStatus.CANCELLED:
                        return True
                return False
            case DimensionDraftStatus.IN_PROGRESS:
                match next_:
                    case DimensionDraftStatus.COMPLETED | DimensionDraftStatus.CANCELLED:
                        return True
                return False
            case DimensionDraftStatus.COMPLETED:
                return next_ == DimensionDraftStatus.CANCELLED
        return False

    def move_to(self, next_: DimensionDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> DimensionDraft:
        return DimensionDraft(
            code=self.code,
            label=self.label,
            name=self.name,
            source=self.source,
            owner_team=self.owner_team,
            approved=self.approved,
            summary=self.summary,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_dimension_draft(code: str, label: str) -> DimensionDraft:
    """Starts a dimension draft in status planned."""
    return DimensionDraft(
        code=code,
        label=label,
        name="",
        source="",
        owner_team="",
        approved=False,
        summary="",
        quantity=0,
        status=DimensionDraftStatus.PLANNED,
    )


class DimensionDraftRule(Protocol):
    """A rule a dimension draft must pass. Check returns its problems, or none."""

    def check(self, item: DimensionDraft) -> list[str]: ...


@dataclass
class DimensionDraftLabelLengthRule:
    max_length: int

    def check(self, item: DimensionDraft) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionDraftRequiredLabelRule:
    message: str

    def check(self, item: DimensionDraft) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionDraftRequiredNameRule:
    message: str

    def check(self, item: DimensionDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionDraftCodePrefixRule:
    prefix: str

    def check(self, item: DimensionDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DimensionDraftQuantityRangeRule:
    min: int
    max: int

    def check(self, item: DimensionDraft) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DimensionDraftNameLengthRule:
    max_length: int

    def check(self, item: DimensionDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionDraftValidator:
    """Runs every rule of a dimension draft."""

    rules: list[DimensionDraftRule]

    def validate(self, item: DimensionDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DimensionDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_draft_validator() -> DimensionDraftValidator:
    return DimensionDraftValidator(
        rules=[DimensionDraftLabelLengthRule(max_length=120), DimensionDraftRequiredLabelRule(message="dimension draft needs this field"), DimensionDraftRequiredNameRule(message="dimension draft needs this field"), DimensionDraftCodePrefixRule(prefix="REF"), DimensionDraftQuantityRangeRule(min=64, max=86400), DimensionDraftNameLengthRule(max_length=64)],
    )


class DimensionDraftStore(Protocol):
    """Keeps dimension drafts by code."""

    def find(self, code: str) -> DimensionDraft | None: ...

    def save(self, item: DimensionDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionDraft]: ...


@dataclass
class MemoryDimensionDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionDraft]
    order: list[str]

    def find(self, code: str) -> DimensionDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionDraft) -> None:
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

    def list(self) -> list[DimensionDraft]:
        out: list[DimensionDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_draft_store() -> DimensionDraftStore:
    return MemoryDimensionDraftStore(items={}, order=[])


@dataclass
class CachedDimensionDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionDraftStore
    entries: dict[str, DimensionDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionDraft]:
        return self.inner.list()


def new_cached_dimension_draft_store(
    inner: MemoryDimensionDraftStore,
    ttl: int,
    clock: Clock,
) -> DimensionDraftStore:
    return CachedDimensionDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionDraftQuery:
    """Selects dimension drafts. Empty fields match all."""

    source: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionDraft) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionDraft]) -> list[DimensionDraft]:
        matched: list[DimensionDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_drafts(store: DimensionDraftStore, query: DimensionDraftQuery) -> list[DimensionDraft]:
    return query.apply(store.list())


@dataclass
class DimensionDraftView:
    """How screens and exports show a dimension draft."""

    code: str
    label: str
    name: str
    source: str
    owner_team: str
    approved: str
    summary_text: str
    quantity_text: str
    status_label: str


def to_dimension_draft_view(item: DimensionDraft) -> DimensionDraftView:
    return DimensionDraftView(
        code=truncate(item.code, 120),
        label=item.label,
        name=item.name,
        source=item.source,
        owner_team=item.owner_team,
        approved=f"{item.approved}",
        summary_text=item.summary,
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_dimension_draft_views(items: list[DimensionDraft]) -> list[DimensionDraftView]:
    views: list[DimensionDraftView] = []
    for item in items:
        views.append(to_dimension_draft_view(item))
    return views


def sum_dimension_draft_view(view: DimensionDraftView) -> float:
    parsed_quantity = int(view.quantity_text)
    return float(parsed_quantity)


@dataclass
class DimensionDraftReport:
    """Totals of dimension drafts by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_dimension_draft_report(title: str, items: list[DimensionDraft], clock: Clock) -> DimensionDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return DimensionDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def dimension_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def classify_dimension_draft(score: float) -> str:
    """Names the band a dimension draft score falls in."""
    if score < 26.6:
        return "high"
    if score < 76.1:
        return "critical"
    if score < 95.6:
        return "minimal"
    return "ok"


def dimension_draft_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_dimension_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dimension-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
