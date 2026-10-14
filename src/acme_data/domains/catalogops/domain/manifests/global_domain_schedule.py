"""Global domain schedules: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalDomainScheduleStatus(StrEnum):
    """Where a global domain schedule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalDomainSchedule:
    """The record of a global domain schedule and its current status."""

    code: str
    name: str
    minimum: float
    phone: str
    attempts: int
    amount: float
    updated_at: int
    status: GlobalDomainScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalDomainScheduleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalDomainScheduleStatus) -> bool:
        match self.status:
            case GlobalDomainScheduleStatus.PROPOSED:
                return next_ == GlobalDomainScheduleStatus.REJECTED or next_ == GlobalDomainScheduleStatus.WITHDRAWN
            case GlobalDomainScheduleStatus.APPROVED:
                return next_ == GlobalDomainScheduleStatus.REJECTED or next_ == GlobalDomainScheduleStatus.WITHDRAWN
            case GlobalDomainScheduleStatus.REJECTED:
                return next_ == GlobalDomainScheduleStatus.WITHDRAWN
        return False

    def move_to(self, next_: GlobalDomainScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global domain schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_exposure(self) -> float:
        return round(self.minimum - self.amount, 2)

    def copy(self) -> GlobalDomainSchedule:
        return GlobalDomainSchedule(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            phone=self.phone,
            attempts=self.attempts,
            amount=self.amount,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_domain_schedule(code: str, name: str) -> GlobalDomainSchedule:
    """Starts a global domain schedule in status proposed."""
    return GlobalDomainSchedule(
        code=code,
        name=name,
        minimum=0.0,
        phone="",
        attempts=0,
        amount=0.0,
        updated_at=0,
        status=GlobalDomainScheduleStatus.PROPOSED,
    )


class GlobalDomainScheduleRule(Protocol):
    """A rule a global domain schedule must pass. Check returns its problems, or none."""

    def check(self, item: GlobalDomainSchedule) -> list[str]: ...


@dataclass
class GlobalDomainScheduleAllowedNameRule:
    allowed: list[str]

    def check(self, item: GlobalDomainSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is out of range"]
        return []


@dataclass
class GlobalDomainScheduleRequiredPhoneRule:
    message: str

    def check(self, item: GlobalDomainSchedule) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDomainScheduleRequiredCodeRule:
    message: str

    def check(self, item: GlobalDomainSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDomainScheduleValidator:
    """Runs every rule of a global domain schedule."""

    rules: list[GlobalDomainScheduleRule]

    def validate(self, item: GlobalDomainSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalDomainSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalDomainSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_domain_schedule_validator() -> GlobalDomainScheduleValidator:
    return GlobalDomainScheduleValidator(
        rules=[GlobalDomainScheduleAllowedNameRule(allowed=[]), GlobalDomainScheduleRequiredPhoneRule(message="global domain schedule needs an entry"), GlobalDomainScheduleRequiredCodeRule(message="global domain schedule needs an entry")],
    )


class GlobalDomainScheduleStore(Protocol):
    """Keeps global domain schedules by code."""

    def find(self, code: str) -> GlobalDomainSchedule | None: ...

    def save(self, item: GlobalDomainSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalDomainSchedule]: ...


@dataclass
class MemoryGlobalDomainScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalDomainSchedule]
    order: list[str]

    def find(self, code: str) -> GlobalDomainSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalDomainSchedule) -> None:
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

    def list(self) -> list[GlobalDomainSchedule]:
        out: list[GlobalDomainSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_domain_schedule_store() -> GlobalDomainScheduleStore:
    return MemoryGlobalDomainScheduleStore(items={}, order=[])


@dataclass
class CachedGlobalDomainScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalDomainScheduleStore
    entries: dict[str, GlobalDomainSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalDomainSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalDomainSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalDomainSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalDomainSchedule]:
        return self.inner.list()


def new_cached_global_domain_schedule_store(
    inner: MemoryGlobalDomainScheduleStore,
    ttl: int,
    clock: Clock,
) -> GlobalDomainScheduleStore:
    return CachedGlobalDomainScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalDomainScheduleQuery:
    """Selects global domain schedules. Empty fields match all."""

    name: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalDomainSchedule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalDomainSchedule]) -> list[GlobalDomainSchedule]:
        matched: list[GlobalDomainSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_domain_schedules(
    store: GlobalDomainScheduleStore,
    query: GlobalDomainScheduleQuery,
) -> list[GlobalDomainSchedule]:
    return query.apply(store.list())


@dataclass
class GlobalDomainScheduleReport:
    """Totals of global domain schedules by name."""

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


def build_global_domain_schedule_report(
    title: str,
    items: list[GlobalDomainSchedule],
    clock: Clock,
) -> GlobalDomainScheduleReport:
    groups: dict[str, list[GlobalDomainSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalDomainSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return GlobalDomainScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalDomainScheduleManager:
    """Moves global domain schedules through their life cycle and keeps a journal of what it did."""

    store: GlobalDomainScheduleStore
    validator: GlobalDomainScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global domain schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalDomainScheduleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global domain schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalDomainScheduleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_domain_schedule_manager(
    store: GlobalDomainScheduleStore,
    clock: Clock,
) -> GlobalDomainScheduleManager:
    return GlobalDomainScheduleManager(
        store=store,
        validator=default_global_domain_schedule_validator(),
        clock=clock,
        journal=[],
    )


def global_domain_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_global_domain_schedule(score: float) -> str:
    """Names the band a global domain schedule score falls in."""
    if score < 35.9:
        return "high"
    if score < 79.1:
        return "ok"
    if score < 91.5:
        return "medium"
    if score < 98.4:
        return "minimal"
    return "critical"


def normalize_global_domain_schedule_code(code: str) -> str:
    """Puts a global domain schedule code in its canonical GDS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GDS-"):
        return clean
    return f"GDS-{clean.replace(' ', '-')}"


def probe_global_domain_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-domain-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
