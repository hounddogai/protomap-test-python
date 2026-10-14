"""Scheduled cursor milestones: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledCursorMilestoneStatus(StrEnum):
    """Where a scheduled cursor milestone is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledCursorMilestone:
    """One scheduled cursor milestone, with what the planners need to act on it."""

    code: str
    title: str
    attempts: int
    summary: str
    category: str
    score: float
    partition: str
    reviewer: str
    status: ScheduledCursorMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCursorMilestoneStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCursorMilestoneStatus) -> bool:
        match self.status:
            case ScheduledCursorMilestoneStatus.OPEN:
                match next_:
                    case ScheduledCursorMilestoneStatus.IN_REVIEW:
                        return True
                return False
            case ScheduledCursorMilestoneStatus.IN_REVIEW:
                match next_:
                    case ScheduledCursorMilestoneStatus.RESOLVED | ScheduledCursorMilestoneStatus.ARCHIVED:
                        return True
                return False
            case ScheduledCursorMilestoneStatus.RESOLVED:
                match next_:
                    case ScheduledCursorMilestoneStatus.REOPENED:
                        return True
                return False
            case ScheduledCursorMilestoneStatus.REOPENED:
                match next_:
                    case ScheduledCursorMilestoneStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledCursorMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled cursor milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_volume(self) -> float:
        return round(float(self.attempts) * self.score, 2)

    def copy(self) -> ScheduledCursorMilestone:
        return ScheduledCursorMilestone(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            summary=self.summary,
            category=self.category,
            score=self.score,
            partition=self.partition,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_scheduled_cursor_milestone(code: str, title: str) -> ScheduledCursorMilestone:
    """Starts a scheduled cursor milestone in status open."""
    return ScheduledCursorMilestone(
        code=code,
        title=title,
        attempts=0,
        summary="",
        category="",
        score=0.0,
        partition="",
        reviewer="",
        status=ScheduledCursorMilestoneStatus.OPEN,
    )


class ScheduledCursorMilestoneRule(Protocol):
    """A rule a scheduled cursor milestone must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCursorMilestone) -> list[str]: ...


@dataclass
class ScheduledCursorMilestoneCategoryLengthRule:
    max_length: int

    def check(self, item: ScheduledCursorMilestone) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCursorMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledCursorMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledCursorMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledCursorMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCursorMilestoneSummaryLengthRule:
    max_length: int

    def check(self, item: ScheduledCursorMilestone) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCursorMilestoneValidator:
    """Runs every rule of a scheduled cursor milestone."""

    rules: list[ScheduledCursorMilestoneRule]

    def validate(self, item: ScheduledCursorMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledCursorMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCursorMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_cursor_milestone_validator() -> ScheduledCursorMilestoneValidator:
    return ScheduledCursorMilestoneValidator(
        rules=[ScheduledCursorMilestoneCategoryLengthRule(max_length=16), ScheduledCursorMilestoneCodePrefixRule(prefix="ACM"), ScheduledCursorMilestoneCodeLengthRule(max_length=3600), ScheduledCursorMilestoneSummaryLengthRule(max_length=16)],
    )


class ScheduledCursorMilestoneStore(Protocol):
    """Keeps scheduled cursor milestones by code."""

    def find(self, code: str) -> ScheduledCursorMilestone | None: ...

    def save(self, item: ScheduledCursorMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCursorMilestone]: ...


@dataclass
class MemoryScheduledCursorMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCursorMilestone]
    order: list[str]

    def find(self, code: str) -> ScheduledCursorMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCursorMilestone) -> None:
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

    def list(self) -> list[ScheduledCursorMilestone]:
        out: list[ScheduledCursorMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_cursor_milestone_store() -> ScheduledCursorMilestoneStore:
    return MemoryScheduledCursorMilestoneStore(items={}, order=[])


@dataclass
class CachedScheduledCursorMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCursorMilestoneStore
    entries: dict[str, ScheduledCursorMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCursorMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCursorMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCursorMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCursorMilestone]:
        return self.inner.list()


def new_cached_scheduled_cursor_milestone_store(
    inner: MemoryScheduledCursorMilestoneStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCursorMilestoneStore:
    return CachedScheduledCursorMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCursorMilestoneQuery:
    """Selects scheduled cursor milestones. Empty fields match all."""

    category: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCursorMilestone) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCursorMilestone]) -> list[ScheduledCursorMilestone]:
        matched: list[ScheduledCursorMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_cursor_milestones(
    store: ScheduledCursorMilestoneStore,
    query: ScheduledCursorMilestoneQuery,
) -> list[ScheduledCursorMilestone]:
    return query.apply(store.list())


@dataclass
class ScheduledCursorMilestoneView:
    """How screens and exports show a scheduled cursor milestone."""

    code: str
    title_text: str
    attempts: str
    summary: str
    category: str
    score: str
    partition_text: str
    reviewer: str
    status_label: str


def to_scheduled_cursor_milestone_view(item: ScheduledCursorMilestone) -> ScheduledCursorMilestoneView:
    return ScheduledCursorMilestoneView(
        code=item.code,
        title_text=item.title,
        attempts=str(item.attempts),
        summary=item.summary,
        category=truncate(item.category, 40),
        score=format(item.score, ".2f"),
        partition_text=truncate(item.partition, 80),
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_cursor_milestone_views(
    items: list[ScheduledCursorMilestone],
) -> list[ScheduledCursorMilestoneView]:
    views: list[ScheduledCursorMilestoneView] = []
    for item in items:
        views.append(to_scheduled_cursor_milestone_view(item))
    return views


def sum_scheduled_cursor_milestone_view(view: ScheduledCursorMilestoneView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_score = float(view.score)
    return float(parsed_attempts) + parsed_score


@dataclass
class ScheduledCursorMilestoneReport:
    """Totals of scheduled cursor milestones by category."""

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


def build_scheduled_cursor_milestone_report(
    title: str,
    items: list[ScheduledCursorMilestone],
    clock: Clock,
) -> ScheduledCursorMilestoneReport:
    groups: dict[str, list[ScheduledCursorMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledCursorMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return ScheduledCursorMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledCursorMilestoneWorkflow:
    """Moves scheduled cursor milestones through their life cycle and keeps a journal of what it did."""

    store: ScheduledCursorMilestoneStore
    validator: ScheduledCursorMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled cursor milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledCursorMilestoneStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled cursor milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledCursorMilestoneStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_scheduled_cursor_milestone_workflow(
    store: ScheduledCursorMilestoneStore,
    clock: Clock,
) -> ScheduledCursorMilestoneWorkflow:
    return ScheduledCursorMilestoneWorkflow(
        store=store,
        validator=default_scheduled_cursor_milestone_validator(),
        clock=clock,
        journal=[],
    )


def normalize_scheduled_cursor_milestone_code(code: str) -> str:
    """Puts a scheduled cursor milestone code in its canonical SCM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCM-"):
        return clean
    return f"SCM-{clean.replace(' ', '-')}"


def probe_scheduled_cursor_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-cursor-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
