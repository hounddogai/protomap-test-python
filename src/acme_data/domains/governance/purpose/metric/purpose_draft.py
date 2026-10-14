"""Purpose drafts: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PurposeDraftStatus(StrEnum):
    """Where a purpose draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PurposeDraft:
    """The record of a purpose draft and its current status."""

    code: str
    title: str
    source: str
    label: str
    rate: float
    dataset_id: str
    budget: float
    segment: str
    ratio: float
    freshness_hours: int
    status: PurposeDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PurposeDraftStatus) -> bool:
        match self.status:
            case PurposeDraftStatus.NEW:
                match next_:
                    case PurposeDraftStatus.QUEUED | PurposeDraftStatus.FAILED:
                        return True
                return False
            case PurposeDraftStatus.QUEUED:
                return next_ == PurposeDraftStatus.RUNNING or next_ == PurposeDraftStatus.FAILED
            case PurposeDraftStatus.RUNNING:
                return next_ == PurposeDraftStatus.FAILED
            case PurposeDraftStatus.DONE:
                match next_:
                    case PurposeDraftStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'purpose draft'} {self.code}"

    def effective_load(self) -> float:
        return round(self.ratio - float(self.freshness_hours), 2)

    def copy(self) -> PurposeDraft:
        return PurposeDraft(
            code=self.code,
            title=self.title,
            source=self.source,
            label=self.label,
            rate=self.rate,
            dataset_id=self.dataset_id,
            budget=self.budget,
            segment=self.segment,
            ratio=self.ratio,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_purpose_draft(code: str, title: str) -> PurposeDraft:
    """Starts a purpose draft in status new."""
    return PurposeDraft(
        code=code,
        title=title,
        source="",
        label="",
        rate=0.0,
        dataset_id="",
        budget=0.0,
        segment="",
        ratio=0.0,
        freshness_hours=0,
        status=PurposeDraftStatus.NEW,
    )


class PurposeDraftRule(Protocol):
    """A rule a purpose draft must pass. Check returns its problems, or none."""

    def check(self, item: PurposeDraft) -> list[str]: ...


@dataclass
class PurposeDraftRequiredSourceRule:
    message: str

    def check(self, item: PurposeDraft) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeDraftSourceLengthRule:
    max_length: int

    def check(self, item: PurposeDraft) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeDraftCodePrefixRule:
    prefix: str

    def check(self, item: PurposeDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PurposeDraftBudgetRangeRule:
    min: float
    max: float

    def check(self, item: PurposeDraft) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PurposeDraftFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: PurposeDraft) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class PurposeDraftValidator:
    """Runs every rule of a purpose draft."""

    rules: list[PurposeDraftRule]

    def validate(self, item: PurposeDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PurposeDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_draft_validator() -> PurposeDraftValidator:
    return PurposeDraftValidator(
        rules=[PurposeDraftRequiredSourceRule(message="purpose draft needs this field"), PurposeDraftSourceLengthRule(max_length=32), PurposeDraftCodePrefixRule(prefix="Q"), PurposeDraftBudgetRangeRule(min=2.8, max=4682.7), PurposeDraftFreshnessHoursRangeRule(min=3600, max=86400)],
    )


class PurposeDraftStore(Protocol):
    """Keeps purpose drafts by code."""

    def find(self, code: str) -> PurposeDraft | None: ...

    def save(self, item: PurposeDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeDraft]: ...


@dataclass
class MemoryPurposeDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeDraft]
    order: list[str]

    def find(self, code: str) -> PurposeDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeDraft) -> None:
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

    def list(self) -> list[PurposeDraft]:
        out: list[PurposeDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_draft_store() -> PurposeDraftStore:
    return MemoryPurposeDraftStore(items={}, order=[])


@dataclass
class CachedPurposeDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeDraftStore
    entries: dict[str, PurposeDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeDraft]:
        return self.inner.list()


def new_cached_purpose_draft_store(inner: MemoryPurposeDraftStore, ttl: int, clock: Clock) -> PurposeDraftStore:
    return CachedPurposeDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeDraftQuery:
    """Selects purpose drafts. Empty fields match all."""

    source: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeDraft) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeDraft]) -> list[PurposeDraft]:
        matched: list[PurposeDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_drafts(store: PurposeDraftStore, query: PurposeDraftQuery) -> list[PurposeDraft]:
    return query.apply(store.list())


@dataclass
class PurposeDraftView:
    """How screens and exports show a purpose draft."""

    code_text: str
    title_text: str
    source: str
    label_text: str
    rate: str
    dataset_id: str
    budget_text: str
    segment: str
    ratio: str
    freshness_hours_text: str
    status_label: str


def to_purpose_draft_view(item: PurposeDraft) -> PurposeDraftView:
    return PurposeDraftView(
        code_text=truncate(item.code, 120),
        title_text=item.title,
        source=item.source,
        label_text=truncate(item.label, 64),
        rate=format(item.rate, ".2f"),
        dataset_id=item.dataset_id,
        budget_text=format(item.budget, ".2f"),
        segment=truncate(item.segment, 80),
        ratio=format(item.ratio, ".2f"),
        freshness_hours_text=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_draft_views(items: list[PurposeDraft]) -> list[PurposeDraftView]:
    views: list[PurposeDraftView] = []
    for item in items:
        views.append(to_purpose_draft_view(item))
    return views


def sum_purpose_draft_view(view: PurposeDraftView) -> float:
    parsed_rate = float(view.rate)
    parsed_budget = float(view.budget_text)
    parsed_ratio = float(view.ratio)
    return parsed_rate + parsed_budget + parsed_ratio


@dataclass
class PurposeDraftReport:
    """Totals of purpose drafts by source."""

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


def build_purpose_draft_report(title: str, items: list[PurposeDraft], clock: Clock) -> PurposeDraftReport:
    groups: dict[str, list[PurposeDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PurposeDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return PurposeDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_purpose_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("purpose-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def purpose_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15167.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15167.0:
            break
        spent += amount
        accepted += 1
    return accepted


def purpose_draft_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
