"""Exposure slots: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExposureSlotStatus(StrEnum):
    """Where a exposure slot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExposureSlot:
    """The record of a exposure slot and its current status."""

    code: str
    name: str
    version: int
    maximum: float
    phone: str
    attempts: int
    expires_at: int
    status: ExposureSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureSlotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExposureSlotStatus) -> bool:
        match self.status:
            case ExposureSlotStatus.REQUESTED:
                match next_:
                    case ExposureSlotStatus.REVOKED:
                        return True
                return False
            case ExposureSlotStatus.GRANTED:
                match next_:
                    case ExposureSlotStatus.REVOKED:
                        return True
                return False
            case ExposureSlotStatus.REVOKED:
                return next_ == ExposureSlotStatus.EXPIRED
        return False

    def move_to(self, next_: ExposureSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_exposure(self) -> float:
        return round(float(self.attempts) - float(self.expires_at), 2)

    def copy(self) -> ExposureSlot:
        return ExposureSlot(
            code=self.code,
            name=self.name,
            version=self.version,
            maximum=self.maximum,
            phone=self.phone,
            attempts=self.attempts,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_exposure_slot(code: str, name: str) -> ExposureSlot:
    """Starts a exposure slot in status requested."""
    return ExposureSlot(
        code=code,
        name=name,
        version=0,
        maximum=0.0,
        phone="",
        attempts=0,
        expires_at=0,
        status=ExposureSlotStatus.REQUESTED,
    )


class ExposureSlotRule(Protocol):
    """A rule a exposure slot must pass. Check returns its problems, or none."""

    def check(self, item: ExposureSlot) -> list[str]: ...


@dataclass
class ExposureSlotAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ExposureSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class ExposureSlotCodePrefixRule:
    prefix: str

    def check(self, item: ExposureSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExposureSlotPhoneLengthRule:
    max_length: int

    def check(self, item: ExposureSlot) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureSlotValidator:
    """Runs every rule of a exposure slot."""

    rules: list[ExposureSlotRule]

    def validate(self, item: ExposureSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExposureSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_slot_validator() -> ExposureSlotValidator:
    return ExposureSlotValidator(
        rules=[ExposureSlotAllowedCodeRule(allowed=["strict", "batched"]), ExposureSlotCodePrefixRule(prefix="X"), ExposureSlotPhoneLengthRule(max_length=1000)],
    )


class ExposureSlotStore(Protocol):
    """Keeps exposure slots by code."""

    def find(self, code: str) -> ExposureSlot | None: ...

    def save(self, item: ExposureSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureSlot]: ...


@dataclass
class MemoryExposureSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureSlot]
    order: list[str]

    def find(self, code: str) -> ExposureSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureSlot) -> None:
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

    def list(self) -> list[ExposureSlot]:
        out: list[ExposureSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_slot_store() -> ExposureSlotStore:
    return MemoryExposureSlotStore(items={}, order=[])


@dataclass
class CachedExposureSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureSlotStore
    entries: dict[str, ExposureSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureSlot]:
        return self.inner.list()


def new_cached_exposure_slot_store(inner: MemoryExposureSlotStore, ttl: int, clock: Clock) -> ExposureSlotStore:
    return CachedExposureSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureSlotQuery:
    """Selects exposure slots. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureSlot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureSlot]) -> list[ExposureSlot]:
        matched: list[ExposureSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_slots(store: ExposureSlotStore, query: ExposureSlotQuery) -> list[ExposureSlot]:
    return query.apply(store.list())


@dataclass
class ExposureSlotReport:
    """Totals of exposure slots by name."""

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


def build_exposure_slot_report(title: str, items: list[ExposureSlot], clock: Clock) -> ExposureSlotReport:
    groups: dict[str, list[ExposureSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExposureSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return ExposureSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExposureSlotWorkflow:
    """Moves exposure slots through their life cycle and keeps a journal of what it did."""

    store: ExposureSlotStore
    validator: ExposureSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExposureSlotStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExposureSlotStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_exposure_slot_workflow(store: ExposureSlotStore, clock: Clock) -> ExposureSlotWorkflow:
    return ExposureSlotWorkflow(store=store, validator=default_exposure_slot_validator(), clock=clock, journal=[])


def normalize_exposure_slot_code(code: str) -> str:
    """Puts a exposure slot code in its canonical ES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ES-"):
        return clean
    return f"ES-{clean.replace(' ', '-')}"


def exposure_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84163.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84163.0:
            break
        spent += amount
        accepted += 1
    return accepted
