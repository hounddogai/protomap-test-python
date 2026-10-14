"""Backfill groups: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BackfillGroupStatus(StrEnum):
    """Where a backfill group is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BackfillGroup:
    """A backfill group as the backfill team keeps it."""

    code: str
    title: str
    pinned: bool
    reviewer: str
    archived: bool
    country: str
    bytes_scanned: int
    ratio: float
    approved: bool
    status: BackfillGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillGroupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BackfillGroupStatus) -> bool:
        match self.status:
            case BackfillGroupStatus.PLANNED:
                match next_:
                    case BackfillGroupStatus.IN_PROGRESS:
                        return True
                return False
            case BackfillGroupStatus.SCHEDULED:
                match next_:
                    case BackfillGroupStatus.IN_PROGRESS:
                        return True
                return False
            case BackfillGroupStatus.IN_PROGRESS:
                match next_:
                    case BackfillGroupStatus.CANCELLED:
                        return True
                return False
            case BackfillGroupStatus.COMPLETED:
                match next_:
                    case BackfillGroupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'backfill group'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.bytes_scanned) - self.ratio, 2)

    def copy(self) -> BackfillGroup:
        return BackfillGroup(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            reviewer=self.reviewer,
            archived=self.archived,
            country=self.country,
            bytes_scanned=self.bytes_scanned,
            ratio=self.ratio,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_backfill_group(code: str, title: str) -> BackfillGroup:
    """Starts a backfill group in status planned."""
    return BackfillGroup(
        code=code,
        title=title,
        pinned=False,
        reviewer="",
        archived=False,
        country="",
        bytes_scanned=0,
        ratio=0.0,
        approved=False,
        status=BackfillGroupStatus.PLANNED,
    )


class BackfillGroupRule(Protocol):
    """A rule a backfill group must pass. Check returns its problems, or none."""

    def check(self, item: BackfillGroup) -> list[str]: ...


@dataclass
class BackfillGroupCodePrefixRule:
    prefix: str

    def check(self, item: BackfillGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BackfillGroupTitleLengthRule:
    max_length: int

    def check(self, item: BackfillGroup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillGroupBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: BackfillGroup) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillGroupRequiredCodeRule:
    message: str

    def check(self, item: BackfillGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillGroupRequiredCountryRule:
    message: str

    def check(self, item: BackfillGroup) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillGroupRequiredReviewerRule:
    message: str

    def check(self, item: BackfillGroup) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillGroupValidator:
    """Runs every rule of a backfill group."""

    rules: list[BackfillGroupRule]

    def validate(self, item: BackfillGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BackfillGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_group_validator() -> BackfillGroupValidator:
    return BackfillGroupValidator(
        rules=[BackfillGroupCodePrefixRule(prefix="Q"), BackfillGroupTitleLengthRule(max_length=16), BackfillGroupBytesScannedRangeRule(min=255, max=3600), BackfillGroupRequiredCodeRule(message="backfill group needs this field"), BackfillGroupRequiredCountryRule(message="backfill group needs an entry"), BackfillGroupRequiredReviewerRule(message="backfill group needs an entry")],
    )


class BackfillGroupStore(Protocol):
    """Keeps backfill groups by code."""

    def find(self, code: str) -> BackfillGroup | None: ...

    def save(self, item: BackfillGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillGroup]: ...


@dataclass
class MemoryBackfillGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillGroup]
    order: list[str]

    def find(self, code: str) -> BackfillGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillGroup) -> None:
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

    def list(self) -> list[BackfillGroup]:
        out: list[BackfillGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_group_store() -> BackfillGroupStore:
    return MemoryBackfillGroupStore(items={}, order=[])


@dataclass
class CachedBackfillGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillGroupStore
    entries: dict[str, BackfillGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillGroup]:
        return self.inner.list()


def new_cached_backfill_group_store(inner: MemoryBackfillGroupStore, ttl: int, clock: Clock) -> BackfillGroupStore:
    return CachedBackfillGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillGroupQuery:
    """Selects backfill groups. Empty fields match all."""

    country: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillGroup) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillGroup]) -> list[BackfillGroup]:
        matched: list[BackfillGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_groups(store: BackfillGroupStore, query: BackfillGroupQuery) -> list[BackfillGroup]:
    return query.apply(store.list())


@dataclass
class BackfillGroupView:
    """How screens and exports show a backfill group."""

    code_text: str
    title_text: str
    pinned: str
    reviewer_text: str
    archived: str
    country: str
    bytes_scanned: str
    ratio: str
    approved: str
    status_label: str


def to_backfill_group_view(item: BackfillGroup) -> BackfillGroupView:
    return BackfillGroupView(
        code_text=item.code,
        title_text=item.title,
        pinned=f"{item.pinned}",
        reviewer_text=item.reviewer,
        archived=f"{item.archived}",
        country=item.country,
        bytes_scanned=str(item.bytes_scanned),
        ratio=format(item.ratio, ".2f"),
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_backfill_group_views(items: list[BackfillGroup]) -> list[BackfillGroupView]:
    views: list[BackfillGroupView] = []
    for item in items:
        views.append(to_backfill_group_view(item))
    return views


def sum_backfill_group_view(view: BackfillGroupView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_ratio = float(view.ratio)
    return float(parsed_bytes_scanned) + parsed_ratio


@dataclass
class BackfillGroupReport:
    """Totals of backfill groups by country."""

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


def build_backfill_group_report(title: str, items: list[BackfillGroup], clock: Clock) -> BackfillGroupReport:
    groups: dict[str, list[BackfillGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BackfillGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return BackfillGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BackfillGroupWorkflow:
    """Moves backfill groups through their life cycle and keeps a journal of what it did."""

    store: BackfillGroupStore
    validator: BackfillGroupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill group {code} not found")
        self.validator.require_valid(item)
        item.move_to(BackfillGroupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BackfillGroupStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_backfill_group_workflow(store: BackfillGroupStore, clock: Clock) -> BackfillGroupWorkflow:
    return BackfillGroupWorkflow(store=store, validator=default_backfill_group_validator(), clock=clock, journal=[])


def probe_backfill_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("backfill-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_backfill_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
