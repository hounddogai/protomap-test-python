"""Backfill drafts: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BackfillDraftStatus(StrEnum):
    """Where a backfill draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BackfillDraft:
    """The record of a backfill draft and its current status."""

    code: str
    name: str
    column: str
    notes: str
    pinned: bool
    country: str
    grace_days: int
    margin: float
    tags: list[str]
    label: str
    status: BackfillDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BackfillDraftStatus) -> bool:
        match self.status:
            case BackfillDraftStatus.NEW:
                return next_ == BackfillDraftStatus.DONE
            case BackfillDraftStatus.QUEUED:
                return next_ == BackfillDraftStatus.DONE or next_ == BackfillDraftStatus.FAILED
            case BackfillDraftStatus.RUNNING:
                match next_:
                    case BackfillDraftStatus.DONE | BackfillDraftStatus.FAILED:
                        return True
                return False
            case BackfillDraftStatus.DONE:
                match next_:
                    case BackfillDraftStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(self.margin - float(self.grace_days), 2)

    def copy(self) -> BackfillDraft:
        return BackfillDraft(
            code=self.code,
            name=self.name,
            column=self.column,
            notes=self.notes,
            pinned=self.pinned,
            country=self.country,
            grace_days=self.grace_days,
            margin=self.margin,
            tags=self.tags,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_backfill_draft(code: str, name: str) -> BackfillDraft:
    """Starts a backfill draft in status new."""
    return BackfillDraft(
        code=code,
        name=name,
        column="",
        notes="",
        pinned=False,
        country="",
        grace_days=0,
        margin=0.0,
        tags=[],
        label="",
        status=BackfillDraftStatus.NEW,
    )


class BackfillDraftRule(Protocol):
    """A rule a backfill draft must pass. Check returns its problems, or none."""

    def check(self, item: BackfillDraft) -> list[str]: ...


@dataclass
class BackfillDraftMarginRangeRule:
    min: float
    max: float

    def check(self, item: BackfillDraft) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillDraftAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BackfillDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class BackfillDraftNotesLengthRule:
    max_length: int

    def check(self, item: BackfillDraft) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillDraftRequiredNotesRule:
    message: str

    def check(self, item: BackfillDraft) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillDraftValidator:
    """Runs every rule of a backfill draft."""

    rules: list[BackfillDraftRule]

    def validate(self, item: BackfillDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BackfillDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_draft_validator() -> BackfillDraftValidator:
    return BackfillDraftValidator(
        rules=[BackfillDraftMarginRangeRule(min=3.4, max=1191.4), BackfillDraftAllowedCodeRule(allowed=[]), BackfillDraftNotesLengthRule(max_length=86400), BackfillDraftRequiredNotesRule(message="backfill draft needs this field")],
    )


class BackfillDraftStore(Protocol):
    """Keeps backfill drafts by code."""

    def find(self, code: str) -> BackfillDraft | None: ...

    def save(self, item: BackfillDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillDraft]: ...


@dataclass
class MemoryBackfillDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillDraft]
    order: list[str]

    def find(self, code: str) -> BackfillDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillDraft) -> None:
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

    def list(self) -> list[BackfillDraft]:
        out: list[BackfillDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_draft_store() -> BackfillDraftStore:
    return MemoryBackfillDraftStore(items={}, order=[])


@dataclass
class CachedBackfillDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillDraftStore
    entries: dict[str, BackfillDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillDraft]:
        return self.inner.list()


def new_cached_backfill_draft_store(inner: MemoryBackfillDraftStore, ttl: int, clock: Clock) -> BackfillDraftStore:
    return CachedBackfillDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillDraftQuery:
    """Selects backfill drafts. Empty fields match all."""

    country: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillDraft) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillDraft]) -> list[BackfillDraft]:
        matched: list[BackfillDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_drafts(store: BackfillDraftStore, query: BackfillDraftQuery) -> list[BackfillDraft]:
    return query.apply(store.list())


@dataclass
class BackfillDraftView:
    """How screens and exports show a backfill draft."""

    code: str
    name: str
    column: str
    notes: str
    pinned: str
    country: str
    grace_days: str
    margin: str
    label: str
    status_label: str


def to_backfill_draft_view(item: BackfillDraft) -> BackfillDraftView:
    return BackfillDraftView(
        code=item.code,
        name=item.name,
        column=truncate(item.column, 40),
        notes=item.notes,
        pinned=f"{item.pinned}",
        country=truncate(item.country, 80),
        grace_days=str(item.grace_days),
        margin=format(item.margin, ".2f"),
        label=item.label,
        status_label=f"{item.status}".upper(),
    )


def to_backfill_draft_views(items: list[BackfillDraft]) -> list[BackfillDraftView]:
    views: list[BackfillDraftView] = []
    for item in items:
        views.append(to_backfill_draft_view(item))
    return views


def sum_backfill_draft_view(view: BackfillDraftView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_margin = float(view.margin)
    return float(parsed_grace_days) + parsed_margin


@dataclass
class BackfillDraftReport:
    """Totals of backfill drafts by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_backfill_draft_report(title: str, items: list[BackfillDraft], clock: Clock) -> BackfillDraftReport:
    groups: dict[str, list[BackfillDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BackfillDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return BackfillDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def backfill_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97154.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97154.0:
            break
        spent += amount
        accepted += 1
    return accepted


def backfill_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_backfill_draft_code(code: str) -> str:
    """Puts a backfill draft code in its canonical BD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BD-"):
        return clean
    return f"BD-{clean.replace(' ', '-')}"


def classify_backfill_draft(score: float) -> str:
    """Names the band a backfill draft score falls in."""
    if score < 36.0:
        return "low"
    if score < 60.9:
        return "ok"
    return "watch"
