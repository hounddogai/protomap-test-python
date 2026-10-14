"""Sync run proposals: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.bundle.cursor_bundle import CursorBundle
from acme_data.domains.ingestion.cursor.bundle.cursor_rule import cursor_rule_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SyncRunProposalStatus(StrEnum):
    """Where a sync run proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SyncRunProposal:
    """A sync run proposal as the sync run team keeps it."""

    code: str
    label: str
    phone: str
    duration_minutes: int
    category: str
    created_at: int
    version: int
    margin: float
    status: SyncRunProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SyncRunProposalStatus) -> bool:
        match self.status:
            case SyncRunProposalStatus.PROPOSED:
                match next_:
                    case SyncRunProposalStatus.APPROVED:
                        return True
                return False
            case SyncRunProposalStatus.APPROVED:
                return next_ == SyncRunProposalStatus.REJECTED or next_ == SyncRunProposalStatus.WITHDRAWN
            case SyncRunProposalStatus.REJECTED:
                return next_ == SyncRunProposalStatus.WITHDRAWN
        return False

    def move_to(self, next_: SyncRunProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_value(self) -> float:
        return round(float(self.version) + float(self.created_at), 2)

    def copy(self) -> SyncRunProposal:
        return SyncRunProposal(
            code=self.code,
            label=self.label,
            phone=self.phone,
            duration_minutes=self.duration_minutes,
            category=self.category,
            created_at=self.created_at,
            version=self.version,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_sync_run_proposal(code: str, label: str) -> SyncRunProposal:
    """Starts a sync run proposal in status proposed."""
    return SyncRunProposal(
        code=code,
        label=label,
        phone="",
        duration_minutes=0,
        category="",
        created_at=0,
        version=0,
        margin=0.0,
        status=SyncRunProposalStatus.PROPOSED,
    )


class SyncRunProposalRule(Protocol):
    """A rule a sync run proposal must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunProposal) -> list[str]: ...


@dataclass
class SyncRunProposalRequiredCodeRule:
    message: str

    def check(self, item: SyncRunProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunProposalVersionRangeRule:
    min: int
    max: int

    def check(self, item: SyncRunProposal) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class SyncRunProposalLabelLengthRule:
    max_length: int

    def check(self, item: SyncRunProposal) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunProposalCodeLengthRule:
    max_length: int

    def check(self, item: SyncRunProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunProposalMarginRangeRule:
    min: float
    max: float

    def check(self, item: SyncRunProposal) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class SyncRunProposalPhoneLengthRule:
    max_length: int

    def check(self, item: SyncRunProposal) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunProposalValidator:
    """Runs every rule of a sync run proposal."""

    rules: list[SyncRunProposalRule]

    def validate(self, item: SyncRunProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_proposal_validator() -> SyncRunProposalValidator:
    return SyncRunProposalValidator(
        rules=[SyncRunProposalRequiredCodeRule(message="sync run proposal needs a value"), SyncRunProposalVersionRangeRule(min=16, max=64), SyncRunProposalLabelLengthRule(max_length=16), SyncRunProposalCodeLengthRule(max_length=120), SyncRunProposalMarginRangeRule(min=8.6, max=4728.4), SyncRunProposalPhoneLengthRule(max_length=86400)],
    )


class SyncRunProposalStore(Protocol):
    """Keeps sync run proposals by code."""

    def find(self, code: str) -> SyncRunProposal | None: ...

    def save(self, item: SyncRunProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunProposal]: ...


@dataclass
class MemorySyncRunProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunProposal]
    order: list[str]

    def find(self, code: str) -> SyncRunProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunProposal) -> None:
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

    def list(self) -> list[SyncRunProposal]:
        out: list[SyncRunProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_proposal_store() -> SyncRunProposalStore:
    return MemorySyncRunProposalStore(items={}, order=[])


@dataclass
class CachedSyncRunProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunProposalStore
    entries: dict[str, SyncRunProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunProposal]:
        return self.inner.list()


def new_cached_sync_run_proposal_store(
    inner: MemorySyncRunProposalStore,
    ttl: int,
    clock: Clock,
) -> SyncRunProposalStore:
    return CachedSyncRunProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunProposalQuery:
    """Selects sync run proposals. Empty fields match all."""

    category: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunProposal) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunProposal]) -> list[SyncRunProposal]:
        matched: list[SyncRunProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_proposals(store: SyncRunProposalStore, query: SyncRunProposalQuery) -> list[SyncRunProposal]:
    return query.apply(store.list())


class SyncRunProposalAdjuster(Protocol):
    """One step of the sync run proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunProposal, value: float) -> float: ...


@dataclass
class MinimumSyncRunProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SyncRunProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SyncRunProposalVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: SyncRunProposal, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class PercentSyncRunProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SyncRunProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SyncRunProposalEngine:
    """Runs the sync run proposal steps in order and keeps a trace of each."""

    steps: list[SyncRunProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SyncRunProposal) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_sync_run_proposal_engine() -> SyncRunProposalEngine:
    return SyncRunProposalEngine(
        steps=[MinimumSyncRunProposalAdjuster(minimum=40.0), SyncRunProposalVersionOffsetAdjuster(weight=1.72), PercentSyncRunProposalAdjuster(percent=14.8)],
        trace=[],
        floor=4.3,
        ceiling=61434.9,
    )


@dataclass
class SyncRunProposalView:
    """How screens and exports show a sync run proposal."""

    code: str
    label_text: str
    phone_text: str
    duration_minutes: str
    category_text: str
    created_at: str
    version_text: str
    margin: str
    status_label: str


def to_sync_run_proposal_view(item: SyncRunProposal) -> SyncRunProposalView:
    return SyncRunProposalView(
        code=item.code,
        label_text=item.label,
        phone_text=truncate(item.phone, 64),
        duration_minutes=str(item.duration_minutes),
        category_text=item.category,
        created_at=str(item.created_at),
        version_text=str(item.version),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_proposal_views(items: list[SyncRunProposal]) -> list[SyncRunProposalView]:
    views: list[SyncRunProposalView] = []
    for item in items:
        views.append(to_sync_run_proposal_view(item))
    return views


def sum_sync_run_proposal_view(view: SyncRunProposalView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_created_at = int(view.created_at)
    parsed_version = int(view.version_text)
    return float(parsed_duration_minutes) + float(parsed_created_at) + float(parsed_version)


@dataclass
class SyncRunProposalReport:
    """Totals of sync run proposals by category."""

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


def build_sync_run_proposal_report(title: str, items: list[SyncRunProposal], clock: Clock) -> SyncRunProposalReport:
    groups: dict[str, list[SyncRunProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SyncRunProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return SyncRunProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_sync_run_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_sync_run_proposal(score: float) -> str:
    """Names the band a sync run proposal score falls in."""
    if score < 9.6:
        return "minimal"
    if score < 45.7:
        return "high"
    if score < 51.5:
        return "watch"
    if score < 66.0:
        return "medium"
    return "elevated"


def sync_run_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def sync_run_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_cursor_bundles_for_proposal(items: list[CursorBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_sync_run_proposals_from_bundle(items: list[CursorBundle]) -> list[SyncRunProposal]:
    out: list[SyncRunProposal] = []
    for item in items:
        derived = new_sync_run_proposal(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_sync_run_proposal(item: SyncRunProposal) -> float:
    return cursor_rule_weight(1, True)
