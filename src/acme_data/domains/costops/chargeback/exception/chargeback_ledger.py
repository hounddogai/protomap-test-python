"""Chargeback ledgers: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ChargebackLedgerStatus(StrEnum):
    """Where a chargeback ledger is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ChargebackLedger:
    """A chargeback ledger. Its code is unique within a tenant."""

    code: str
    name: str
    minimum: float
    locale: str
    attempts: int
    updated_at: int
    status: ChargebackLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackLedgerStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ChargebackLedgerStatus) -> bool:
        match self.status:
            case ChargebackLedgerStatus.REQUESTED:
                match next_:
                    case ChargebackLedgerStatus.GRANTED | ChargebackLedgerStatus.REVOKED:
                        return True
                return False
            case ChargebackLedgerStatus.GRANTED:
                return next_ == ChargebackLedgerStatus.EXPIRED
            case ChargebackLedgerStatus.REVOKED:
                match next_:
                    case ChargebackLedgerStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ChargebackLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_volume(self) -> float:
        return round(float(self.updated_at) + float(self.attempts), 2)

    def copy(self) -> ChargebackLedger:
        return ChargebackLedger(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            locale=self.locale,
            attempts=self.attempts,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_chargeback_ledger(code: str, name: str) -> ChargebackLedger:
    """Starts a chargeback ledger in status requested."""
    return ChargebackLedger(
        code=code,
        name=name,
        minimum=0.0,
        locale="",
        attempts=0,
        updated_at=0,
        status=ChargebackLedgerStatus.REQUESTED,
    )


class ChargebackLedgerRule(Protocol):
    """A rule a chargeback ledger must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackLedger) -> list[str]: ...


@dataclass
class ChargebackLedgerUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ChargebackLedger) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class ChargebackLedgerLocaleLengthRule:
    max_length: int

    def check(self, item: ChargebackLedger) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackLedgerRequiredNameRule:
    message: str

    def check(self, item: ChargebackLedger) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackLedgerCodePrefixRule:
    prefix: str

    def check(self, item: ChargebackLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ChargebackLedgerNameLengthRule:
    max_length: int

    def check(self, item: ChargebackLedger) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackLedgerAllowedNameRule:
    allowed: list[str]

    def check(self, item: ChargebackLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class ChargebackLedgerValidator:
    """Runs every rule of a chargeback ledger."""

    rules: list[ChargebackLedgerRule]

    def validate(self, item: ChargebackLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ChargebackLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_ledger_validator() -> ChargebackLedgerValidator:
    return ChargebackLedgerValidator(
        rules=[ChargebackLedgerUpdatedAtRangeRule(min=64, max=80), ChargebackLedgerLocaleLengthRule(max_length=16), ChargebackLedgerRequiredNameRule(message="chargeback ledger needs a value"), ChargebackLedgerCodePrefixRule(prefix="X"), ChargebackLedgerNameLengthRule(max_length=120), ChargebackLedgerAllowedNameRule(allowed=["batched", "strict", "scheduled"])],
    )


class ChargebackLedgerStore(Protocol):
    """Keeps chargeback ledgers by code."""

    def find(self, code: str) -> ChargebackLedger | None: ...

    def save(self, item: ChargebackLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackLedger]: ...


@dataclass
class MemoryChargebackLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackLedger]
    order: list[str]

    def find(self, code: str) -> ChargebackLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackLedger) -> None:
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

    def list(self) -> list[ChargebackLedger]:
        out: list[ChargebackLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_ledger_store() -> ChargebackLedgerStore:
    return MemoryChargebackLedgerStore(items={}, order=[])


@dataclass
class CachedChargebackLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackLedgerStore
    entries: dict[str, ChargebackLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackLedger]:
        return self.inner.list()


def new_cached_chargeback_ledger_store(
    inner: MemoryChargebackLedgerStore,
    ttl: int,
    clock: Clock,
) -> ChargebackLedgerStore:
    return CachedChargebackLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ChargebackLedgerQuery:
    """Selects chargeback ledgers. Empty fields match all."""

    locale: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackLedger) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackLedger]) -> list[ChargebackLedger]:
        matched: list[ChargebackLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_ledgers(store: ChargebackLedgerStore, query: ChargebackLedgerQuery) -> list[ChargebackLedger]:
    return query.apply(store.list())


class ChargebackLedgerStep(Protocol):
    """One step of the chargeback ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackLedger, value: float) -> float: ...


@dataclass
class CapChargebackLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ChargebackLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedChargebackLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ChargebackLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingChargebackLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ChargebackLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumChargebackLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ChargebackLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChargebackLedgerEngine:
    """Runs the chargeback ledger steps in order and keeps a trace of each."""

    steps: list[ChargebackLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ChargebackLedger) -> float:
        current = item.net_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ChargebackLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_chargeback_ledger_engine(flags: Registry) -> ChargebackLedgerEngine:
    return ChargebackLedgerEngine(
        steps=[CapChargebackLedgerAdjuster(cap=31920.0), FlaggedChargebackLedgerAdjuster(flags=flags, flag="chargeback-ledger-adaptive", percent=2.0), RoundingChargebackLedgerAdjuster(step=0.05), MinimumChargebackLedgerAdjuster(minimum=40.3)],
        trace=[],
        floor=4.3,
        ceiling=74690.8,
    )


@dataclass
class ChargebackLedgerService:
    """Moves chargeback ledgers through their life cycle and keeps a journal of what it did."""

    store: ChargebackLedgerStore
    validator: ChargebackLedgerValidator
    clock: Clock
    journal: list[str]
    engine: ChargebackLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(ChargebackLedgerStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ChargebackLedgerStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback ledger {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_chargeback_ledger_service(
    store: ChargebackLedgerStore,
    clock: Clock,
    flags: Registry,
) -> ChargebackLedgerService:
    return ChargebackLedgerService(
        store=store,
        validator=default_chargeback_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_chargeback_ledger_engine(flags),
    )


def chargeback_ledger_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_chargeback_ledger_code(code: str) -> str:
    """Puts a chargeback ledger code in its canonical CL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CL-"):
        return clean
    return f"CL-{clean.replace(' ', '-')}"


def probe_chargeback_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("chargeback-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def chargeback_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
