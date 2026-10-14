"""Strict training run thresholds: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictTrainingRunThresholdStatus(StrEnum):
    """Where a strict training run threshold is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictTrainingRunThreshold:
    """A strict training run threshold as the training run team keeps it."""

    code: str
    title: str
    name: str
    ends_at: int
    grace_days: int
    notes: str
    score: float
    retries: int
    approved: bool
    status: StrictTrainingRunThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictTrainingRunThresholdStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictTrainingRunThresholdStatus) -> bool:
        match self.status:
            case StrictTrainingRunThresholdStatus.OPEN:
                match next_:
                    case StrictTrainingRunThresholdStatus.IN_REVIEW | StrictTrainingRunThresholdStatus.ARCHIVED:
                        return True
                return False
            case StrictTrainingRunThresholdStatus.IN_REVIEW:
                return next_ == StrictTrainingRunThresholdStatus.ARCHIVED
            case StrictTrainingRunThresholdStatus.RESOLVED:
                return next_ == StrictTrainingRunThresholdStatus.REOPENED
            case StrictTrainingRunThresholdStatus.REOPENED:
                match next_:
                    case StrictTrainingRunThresholdStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictTrainingRunThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict training run threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'strict training run threshold'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.retries) * float(self.grace_days), 2)

    def copy(self) -> StrictTrainingRunThreshold:
        return StrictTrainingRunThreshold(
            code=self.code,
            title=self.title,
            name=self.name,
            ends_at=self.ends_at,
            grace_days=self.grace_days,
            notes=self.notes,
            score=self.score,
            retries=self.retries,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_training_run_threshold(code: str, title: str) -> StrictTrainingRunThreshold:
    """Starts a strict training run threshold in status open."""
    return StrictTrainingRunThreshold(
        code=code,
        title=title,
        name="",
        ends_at=0,
        grace_days=0,
        notes="",
        score=0.0,
        retries=0,
        approved=False,
        status=StrictTrainingRunThresholdStatus.OPEN,
    )


class StrictTrainingRunThresholdRule(Protocol):
    """A rule a strict training run threshold must pass. Check returns its problems, or none."""

    def check(self, item: StrictTrainingRunThreshold) -> list[str]: ...


@dataclass
class StrictTrainingRunThresholdRequiredTitleRule:
    message: str

    def check(self, item: StrictTrainingRunThreshold) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictTrainingRunThresholdTitleLengthRule:
    max_length: int

    def check(self, item: StrictTrainingRunThreshold) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictTrainingRunThresholdCodeLengthRule:
    max_length: int

    def check(self, item: StrictTrainingRunThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictTrainingRunThresholdGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: StrictTrainingRunThreshold) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictTrainingRunThresholdAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StrictTrainingRunThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class StrictTrainingRunThresholdCodePrefixRule:
    prefix: str

    def check(self, item: StrictTrainingRunThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictTrainingRunThresholdValidator:
    """Runs every rule of a strict training run threshold."""

    rules: list[StrictTrainingRunThresholdRule]

    def validate(self, item: StrictTrainingRunThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictTrainingRunThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictTrainingRunThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_training_run_threshold_validator() -> StrictTrainingRunThresholdValidator:
    return StrictTrainingRunThresholdValidator(
        rules=[StrictTrainingRunThresholdRequiredTitleRule(message="strict training run threshold needs a value"), StrictTrainingRunThresholdTitleLengthRule(max_length=255), StrictTrainingRunThresholdCodeLengthRule(max_length=16), StrictTrainingRunThresholdGraceDaysRangeRule(min=64, max=120), StrictTrainingRunThresholdAllowedCodeRule(allowed=["weighted", "capped", "lenient"]), StrictTrainingRunThresholdCodePrefixRule(prefix="REF")],
    )


class StrictTrainingRunThresholdStore(Protocol):
    """Keeps strict training run thresholds by code."""

    def find(self, code: str) -> StrictTrainingRunThreshold | None: ...

    def save(self, item: StrictTrainingRunThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictTrainingRunThreshold]: ...


@dataclass
class MemoryStrictTrainingRunThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictTrainingRunThreshold]
    order: list[str]

    def find(self, code: str) -> StrictTrainingRunThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictTrainingRunThreshold) -> None:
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

    def list(self) -> list[StrictTrainingRunThreshold]:
        out: list[StrictTrainingRunThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_training_run_threshold_store() -> StrictTrainingRunThresholdStore:
    return MemoryStrictTrainingRunThresholdStore(items={}, order=[])


@dataclass
class CachedStrictTrainingRunThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictTrainingRunThresholdStore
    entries: dict[str, StrictTrainingRunThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictTrainingRunThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictTrainingRunThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictTrainingRunThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictTrainingRunThreshold]:
        return self.inner.list()


def new_cached_strict_training_run_threshold_store(
    inner: MemoryStrictTrainingRunThresholdStore,
    ttl: int,
    clock: Clock,
) -> StrictTrainingRunThresholdStore:
    return CachedStrictTrainingRunThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictTrainingRunThresholdQuery:
    """Selects strict training run thresholds. Empty fields match all."""

    title: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictTrainingRunThreshold) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictTrainingRunThreshold]) -> list[StrictTrainingRunThreshold]:
        matched: list[StrictTrainingRunThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_training_run_thresholds(
    store: StrictTrainingRunThresholdStore,
    query: StrictTrainingRunThresholdQuery,
) -> list[StrictTrainingRunThreshold]:
    return query.apply(store.list())


@dataclass
class StrictTrainingRunThresholdView:
    """How screens and exports show a strict training run threshold."""

    code_text: str
    title_text: str
    name: str
    ends_at: str
    grace_days_text: str
    notes: str
    score_text: str
    retries: str
    approved: str
    status_label: str


def to_strict_training_run_threshold_view(item: StrictTrainingRunThreshold) -> StrictTrainingRunThresholdView:
    return StrictTrainingRunThresholdView(
        code_text=item.code,
        title_text=item.title,
        name=item.name,
        ends_at=str(item.ends_at),
        grace_days_text=str(item.grace_days),
        notes=item.notes,
        score_text=format(item.score, ".2f"),
        retries=str(item.retries),
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_strict_training_run_threshold_views(
    items: list[StrictTrainingRunThreshold],
) -> list[StrictTrainingRunThresholdView]:
    views: list[StrictTrainingRunThresholdView] = []
    for item in items:
        views.append(to_strict_training_run_threshold_view(item))
    return views


def sum_strict_training_run_threshold_view(view: StrictTrainingRunThresholdView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_grace_days = int(view.grace_days_text)
    parsed_score = float(view.score_text)
    return float(parsed_ends_at) + float(parsed_grace_days) + parsed_score


@dataclass
class StrictTrainingRunThresholdReport:
    """Totals of strict training run thresholds by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_strict_training_run_threshold_report(
    title: str,
    items: list[StrictTrainingRunThreshold],
    clock: Clock,
) -> StrictTrainingRunThresholdReport:
    groups: dict[str, list[StrictTrainingRunThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictTrainingRunThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return StrictTrainingRunThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictTrainingRunThresholdWorkflow:
    """Moves strict training run thresholds through their life cycle and keeps a journal of what it did."""

    store: StrictTrainingRunThresholdStore
    validator: StrictTrainingRunThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict training run threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictTrainingRunThresholdStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict training run threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictTrainingRunThresholdStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_strict_training_run_threshold_workflow(
    store: StrictTrainingRunThresholdStore,
    clock: Clock,
) -> StrictTrainingRunThresholdWorkflow:
    return StrictTrainingRunThresholdWorkflow(
        store=store,
        validator=default_strict_training_run_threshold_validator(),
        clock=clock,
        journal=[],
    )


def strict_training_run_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def strict_training_run_threshold_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
