"""Lenient schedule targets: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientScheduleTargetStatus(StrEnum):
    """Where a lenient schedule target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientScheduleTarget:
    """One lenient schedule target, with what the planners need to act on it."""

    code: str
    label: str
    country: str
    limit: int
    rate: float
    duration_minutes: int
    approved: bool
    partition: str
    created_at: int
    status: LenientScheduleTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientScheduleTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientScheduleTargetStatus) -> bool:
        match self.status:
            case LenientScheduleTargetStatus.NEW:
                match next_:
                    case LenientScheduleTargetStatus.FAILED:
                        return True
                return False
            case LenientScheduleTargetStatus.QUEUED:
                return next_ == LenientScheduleTargetStatus.DONE or next_ == LenientScheduleTargetStatus.FAILED
            case LenientScheduleTargetStatus.RUNNING:
                match next_:
                    case LenientScheduleTargetStatus.DONE | LenientScheduleTargetStatus.FAILED:
                        return True
                return False
            case LenientScheduleTargetStatus.DONE:
                match next_:
                    case LenientScheduleTargetStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientScheduleTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient schedule target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'lenient schedule target'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.limit) + self.rate, 2)

    def copy(self) -> LenientScheduleTarget:
        return LenientScheduleTarget(
            code=self.code,
            label=self.label,
            country=self.country,
            limit=self.limit,
            rate=self.rate,
            duration_minutes=self.duration_minutes,
            approved=self.approved,
            partition=self.partition,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_lenient_schedule_target(code: str, label: str) -> LenientScheduleTarget:
    """Starts a lenient schedule target in status new."""
    return LenientScheduleTarget(
        code=code,
        label=label,
        country="",
        limit=0,
        rate=0.0,
        duration_minutes=0,
        approved=False,
        partition="",
        created_at=0,
        status=LenientScheduleTargetStatus.NEW,
    )


class LenientScheduleTargetRule(Protocol):
    """A rule a lenient schedule target must pass. Check returns its problems, or none."""

    def check(self, item: LenientScheduleTarget) -> list[str]: ...


@dataclass
class LenientScheduleTargetPartitionLengthRule:
    max_length: int

    def check(self, item: LenientScheduleTarget) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientScheduleTargetRequiredCountryRule:
    message: str

    def check(self, item: LenientScheduleTarget) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientScheduleTargetRequiredLabelRule:
    message: str

    def check(self, item: LenientScheduleTarget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientScheduleTargetValidator:
    """Runs every rule of a lenient schedule target."""

    rules: list[LenientScheduleTargetRule]

    def validate(self, item: LenientScheduleTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientScheduleTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientScheduleTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_schedule_target_validator() -> LenientScheduleTargetValidator:
    return LenientScheduleTargetValidator(
        rules=[LenientScheduleTargetPartitionLengthRule(max_length=3600), LenientScheduleTargetRequiredCountryRule(message="lenient schedule target needs a value"), LenientScheduleTargetRequiredLabelRule(message="lenient schedule target needs an entry")],
    )


class LenientScheduleTargetStore(Protocol):
    """Keeps lenient schedule targets by code."""

    def find(self, code: str) -> LenientScheduleTarget | None: ...

    def save(self, item: LenientScheduleTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientScheduleTarget]: ...


@dataclass
class MemoryLenientScheduleTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientScheduleTarget]
    order: list[str]

    def find(self, code: str) -> LenientScheduleTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientScheduleTarget) -> None:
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

    def list(self) -> list[LenientScheduleTarget]:
        out: list[LenientScheduleTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_schedule_target_store() -> LenientScheduleTargetStore:
    return MemoryLenientScheduleTargetStore(items={}, order=[])


@dataclass
class CachedLenientScheduleTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientScheduleTargetStore
    entries: dict[str, LenientScheduleTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientScheduleTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientScheduleTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientScheduleTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientScheduleTarget]:
        return self.inner.list()


def new_cached_lenient_schedule_target_store(
    inner: MemoryLenientScheduleTargetStore,
    ttl: int,
    clock: Clock,
) -> LenientScheduleTargetStore:
    return CachedLenientScheduleTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientScheduleTargetQuery:
    """Selects lenient schedule targets. Empty fields match all."""

    country: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientScheduleTarget) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientScheduleTarget]) -> list[LenientScheduleTarget]:
        matched: list[LenientScheduleTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_schedule_targets(
    store: LenientScheduleTargetStore,
    query: LenientScheduleTargetQuery,
) -> list[LenientScheduleTarget]:
    return query.apply(store.list())


@dataclass
class LenientScheduleTargetView:
    """How screens and exports show a lenient schedule target."""

    code: str
    label_text: str
    country_text: str
    limit_text: str
    rate: str
    duration_minutes: str
    approved: str
    partition: str
    created_at_text: str
    status_label: str


def to_lenient_schedule_target_view(item: LenientScheduleTarget) -> LenientScheduleTargetView:
    return LenientScheduleTargetView(
        code=truncate(item.code, 120),
        label_text=item.label,
        country_text=truncate(item.country, 40),
        limit_text=str(item.limit),
        rate=format(item.rate, ".2f"),
        duration_minutes=str(item.duration_minutes),
        approved=f"{item.approved}",
        partition=item.partition,
        created_at_text=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_schedule_target_views(items: list[LenientScheduleTarget]) -> list[LenientScheduleTargetView]:
    views: list[LenientScheduleTargetView] = []
    for item in items:
        views.append(to_lenient_schedule_target_view(item))
    return views


def sum_lenient_schedule_target_view(view: LenientScheduleTargetView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_rate = float(view.rate)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_limit) + parsed_rate + float(parsed_duration_minutes)


@dataclass
class LenientScheduleTargetReport:
    """Totals of lenient schedule targets by country."""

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


def build_lenient_schedule_target_report(
    title: str,
    items: list[LenientScheduleTarget],
    clock: Clock,
) -> LenientScheduleTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientScheduleTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientScheduleTargetWorkflow:
    """Moves lenient schedule targets through their life cycle and keeps a journal of what it did."""

    store: LenientScheduleTargetStore
    validator: LenientScheduleTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient schedule target {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientScheduleTargetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient schedule target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientScheduleTargetStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_schedule_target_workflow(
    store: LenientScheduleTargetStore,
    clock: Clock,
) -> LenientScheduleTargetWorkflow:
    return LenientScheduleTargetWorkflow(
        store=store,
        validator=default_lenient_schedule_target_validator(),
        clock=clock,
        journal=[],
    )


def merge_lenient_schedule_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_lenient_schedule_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-schedule-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_schedule_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
