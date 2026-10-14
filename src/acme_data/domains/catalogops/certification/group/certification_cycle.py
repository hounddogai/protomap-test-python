"""Certification cycles: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CertificationCycleStatus(StrEnum):
    """Where a certification cycle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CertificationCycle:
    """One certification cycle, with what the planners need to act on it."""

    code: str
    title: str
    checksum: str
    capacity: int
    timezone: str
    freshness_hours: int
    status: CertificationCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationCycleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CertificationCycleStatus) -> bool:
        match self.status:
            case CertificationCycleStatus.CREATED:
                return next_ == CertificationCycleStatus.PUBLISHED
            case CertificationCycleStatus.VALIDATED:
                match next_:
                    case CertificationCycleStatus.PUBLISHED | CertificationCycleStatus.RETIRED:
                        return True
                return False
            case CertificationCycleStatus.PUBLISHED:
                match next_:
                    case CertificationCycleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_exposure(self) -> float:
        return round(float(self.capacity) + float(self.freshness_hours), 2)

    def copy(self) -> CertificationCycle:
        return CertificationCycle(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            capacity=self.capacity,
            timezone=self.timezone,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_certification_cycle(code: str, title: str) -> CertificationCycle:
    """Starts a certification cycle in status created."""
    return CertificationCycle(
        code=code,
        title=title,
        checksum="",
        capacity=0,
        timezone="",
        freshness_hours=0,
        status=CertificationCycleStatus.CREATED,
    )


class CertificationCycleRule(Protocol):
    """A rule a certification cycle must pass. Check returns its problems, or none."""

    def check(self, item: CertificationCycle) -> list[str]: ...


@dataclass
class CertificationCycleRequiredTitleRule:
    message: str

    def check(self, item: CertificationCycle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationCycleTitleLengthRule:
    max_length: int

    def check(self, item: CertificationCycle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationCycleRequiredTimezoneRule:
    message: str

    def check(self, item: CertificationCycle) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationCycleRequiredChecksumRule:
    message: str

    def check(self, item: CertificationCycle) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationCycleValidator:
    """Runs every rule of a certification cycle."""

    rules: list[CertificationCycleRule]

    def validate(self, item: CertificationCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_cycle_validator() -> CertificationCycleValidator:
    return CertificationCycleValidator(
        rules=[CertificationCycleRequiredTitleRule(message="certification cycle needs a value"), CertificationCycleTitleLengthRule(max_length=80), CertificationCycleRequiredTimezoneRule(message="certification cycle needs an entry"), CertificationCycleRequiredChecksumRule(message="certification cycle needs this field")],
    )


class CertificationCycleStore(Protocol):
    """Keeps certification cycles by code."""

    def find(self, code: str) -> CertificationCycle | None: ...

    def save(self, item: CertificationCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationCycle]: ...


@dataclass
class MemoryCertificationCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationCycle]
    order: list[str]

    def find(self, code: str) -> CertificationCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationCycle) -> None:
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

    def list(self) -> list[CertificationCycle]:
        out: list[CertificationCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_cycle_store() -> CertificationCycleStore:
    return MemoryCertificationCycleStore(items={}, order=[])


@dataclass
class CachedCertificationCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationCycleStore
    entries: dict[str, CertificationCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationCycle]:
        return self.inner.list()


def new_cached_certification_cycle_store(
    inner: MemoryCertificationCycleStore,
    ttl: int,
    clock: Clock,
) -> CertificationCycleStore:
    return CachedCertificationCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationCycleQuery:
    """Selects certification cycles. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationCycle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationCycle]) -> list[CertificationCycle]:
        matched: list[CertificationCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_cycles(
    store: CertificationCycleStore,
    query: CertificationCycleQuery,
) -> list[CertificationCycle]:
    return query.apply(store.list())


@dataclass
class CertificationCycleReport:
    """Totals of certification cycles by title."""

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


def build_certification_cycle_report(
    title: str,
    items: list[CertificationCycle],
    clock: Clock,
) -> CertificationCycleReport:
    groups: dict[str, list[CertificationCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CertificationCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return CertificationCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CertificationCycleDesk:
    """Moves certification cycles through their life cycle and keeps a journal of what it did."""

    store: CertificationCycleStore
    validator: CertificationCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationCycleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationCycleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_certification_cycle_desk(store: CertificationCycleStore, clock: Clock) -> CertificationCycleDesk:
    return CertificationCycleDesk(
        store=store,
        validator=default_certification_cycle_validator(),
        clock=clock,
        journal=[],
    )


def certification_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def certification_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2737.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2737.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_certification_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_certification_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("certification-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
