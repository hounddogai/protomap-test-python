"""Scheduled deployment schedules: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledDeploymentScheduleStatus(StrEnum):
    """Where a scheduled deployment schedule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledDeploymentSchedule:
    """A scheduled deployment schedule. Its code is unique within a tenant."""

    code: str
    name: str
    window_days: int
    watermark: int
    ceiling: float
    limit: int
    quantity: int
    status: ScheduledDeploymentScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledDeploymentScheduleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledDeploymentScheduleStatus) -> bool:
        match self.status:
            case ScheduledDeploymentScheduleStatus.REQUESTED:
                return next_ == ScheduledDeploymentScheduleStatus.GRANTED or next_ == ScheduledDeploymentScheduleStatus.REVOKED
            case ScheduledDeploymentScheduleStatus.GRANTED:
                return next_ == ScheduledDeploymentScheduleStatus.REVOKED or next_ == ScheduledDeploymentScheduleStatus.EXPIRED
            case ScheduledDeploymentScheduleStatus.REVOKED:
                match next_:
                    case ScheduledDeploymentScheduleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledDeploymentScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled deployment schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled deployment schedule'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.watermark) * float(self.quantity), 2)

    def copy(self) -> ScheduledDeploymentSchedule:
        return ScheduledDeploymentSchedule(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            watermark=self.watermark,
            ceiling=self.ceiling,
            limit=self.limit,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_deployment_schedule(code: str, name: str) -> ScheduledDeploymentSchedule:
    """Starts a scheduled deployment schedule in status requested."""
    return ScheduledDeploymentSchedule(
        code=code,
        name=name,
        window_days=0,
        watermark=0,
        ceiling=0.0,
        limit=0,
        quantity=0,
        status=ScheduledDeploymentScheduleStatus.REQUESTED,
    )


class ScheduledDeploymentScheduleRule(Protocol):
    """A rule a scheduled deployment schedule must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledDeploymentSchedule) -> list[str]: ...


@dataclass
class ScheduledDeploymentScheduleWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledDeploymentSchedule) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledDeploymentScheduleCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledDeploymentSchedule) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class ScheduledDeploymentScheduleAllowedNameRule:
    allowed: list[str]

    def check(self, item: ScheduledDeploymentSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class ScheduledDeploymentScheduleCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledDeploymentSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledDeploymentScheduleRequiredCodeRule:
    message: str

    def check(self, item: ScheduledDeploymentSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledDeploymentScheduleValidator:
    """Runs every rule of a scheduled deployment schedule."""

    rules: list[ScheduledDeploymentScheduleRule]

    def validate(self, item: ScheduledDeploymentSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledDeploymentSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledDeploymentSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_deployment_schedule_validator() -> ScheduledDeploymentScheduleValidator:
    return ScheduledDeploymentScheduleValidator(
        rules=[ScheduledDeploymentScheduleWindowDaysRangeRule(min=16, max=16), ScheduledDeploymentScheduleCeilingRangeRule(min=1.9, max=1713.3), ScheduledDeploymentScheduleAllowedNameRule(allowed=["batched"]), ScheduledDeploymentScheduleCodePrefixRule(prefix="REF"), ScheduledDeploymentScheduleRequiredCodeRule(message="scheduled deployment schedule needs a value")],
    )


class ScheduledDeploymentScheduleStore(Protocol):
    """Keeps scheduled deployment schedules by code."""

    def find(self, code: str) -> ScheduledDeploymentSchedule | None: ...

    def save(self, item: ScheduledDeploymentSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledDeploymentSchedule]: ...


@dataclass
class MemoryScheduledDeploymentScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledDeploymentSchedule]
    order: list[str]

    def find(self, code: str) -> ScheduledDeploymentSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledDeploymentSchedule) -> None:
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

    def list(self) -> list[ScheduledDeploymentSchedule]:
        out: list[ScheduledDeploymentSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_deployment_schedule_store() -> ScheduledDeploymentScheduleStore:
    return MemoryScheduledDeploymentScheduleStore(items={}, order=[])


@dataclass
class CachedScheduledDeploymentScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledDeploymentScheduleStore
    entries: dict[str, ScheduledDeploymentSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledDeploymentSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledDeploymentSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledDeploymentSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledDeploymentSchedule]:
        return self.inner.list()


def new_cached_scheduled_deployment_schedule_store(
    inner: MemoryScheduledDeploymentScheduleStore,
    ttl: int,
    clock: Clock,
) -> ScheduledDeploymentScheduleStore:
    return CachedScheduledDeploymentScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledDeploymentScheduleQuery:
    """Selects scheduled deployment schedules. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledDeploymentSchedule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledDeploymentSchedule]) -> list[ScheduledDeploymentSchedule]:
        matched: list[ScheduledDeploymentSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_deployment_schedules(
    store: ScheduledDeploymentScheduleStore,
    query: ScheduledDeploymentScheduleQuery,
) -> list[ScheduledDeploymentSchedule]:
    return query.apply(store.list())


@dataclass
class ScheduledDeploymentScheduleReport:
    """Totals of scheduled deployment schedules by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_scheduled_deployment_schedule_report(
    title: str,
    items: list[ScheduledDeploymentSchedule],
    clock: Clock,
) -> ScheduledDeploymentScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledDeploymentScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledDeploymentScheduleDesk:
    """Moves scheduled deployment schedules through their life cycle and keeps a journal of what it did."""

    store: ScheduledDeploymentScheduleStore
    validator: ScheduledDeploymentScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled deployment schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledDeploymentScheduleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled deployment schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledDeploymentScheduleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_scheduled_deployment_schedule_desk(
    store: ScheduledDeploymentScheduleStore,
    clock: Clock,
) -> ScheduledDeploymentScheduleDesk:
    return ScheduledDeploymentScheduleDesk(
        store=store,
        validator=default_scheduled_deployment_schedule_validator(),
        clock=clock,
        journal=[],
    )


def merge_scheduled_deployment_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_deployment_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def scheduled_deployment_schedule_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
