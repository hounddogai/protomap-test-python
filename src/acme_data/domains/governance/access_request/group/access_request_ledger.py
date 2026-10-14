"""Access request ledgers: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AccessRequestLedgerStatus(StrEnum):
    """Where a access request ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AccessRequestLedger:
    """The record of a access request ledger and its current status."""

    code: str
    title: str
    capacity: int
    quantity: int
    feature_name: str
    status: AccessRequestLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestLedgerStatus) -> bool:
        match self.status:
            case AccessRequestLedgerStatus.DRAFT:
                match next_:
                    case AccessRequestLedgerStatus.ACTIVE | AccessRequestLedgerStatus.SUSPENDED:
                        return True
                return False
            case AccessRequestLedgerStatus.PENDING:
                match next_:
                    case AccessRequestLedgerStatus.SUSPENDED | AccessRequestLedgerStatus.CLOSED:
                        return True
                return False
            case AccessRequestLedgerStatus.ACTIVE:
                match next_:
                    case AccessRequestLedgerStatus.CLOSED:
                        return True
                return False
            case AccessRequestLedgerStatus.SUSPENDED:
                return next_ == AccessRequestLedgerStatus.CLOSED
        return False

    def move_to(self, next_: AccessRequestLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'access request ledger'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.capacity) - float(self.quantity), 2)

    def copy(self) -> AccessRequestLedger:
        return AccessRequestLedger(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            quantity=self.quantity,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_access_request_ledger(code: str, title: str) -> AccessRequestLedger:
    """Starts a access request ledger in status draft."""
    return AccessRequestLedger(
        code=code,
        title=title,
        capacity=0,
        quantity=0,
        feature_name="",
        status=AccessRequestLedgerStatus.DRAFT,
    )


class AccessRequestLedgerRule(Protocol):
    """A rule a access request ledger must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestLedger) -> list[str]: ...


@dataclass
class AccessRequestLedgerCodePrefixRule:
    prefix: str

    def check(self, item: AccessRequestLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AccessRequestLedgerAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AccessRequestLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class AccessRequestLedgerTitleLengthRule:
    max_length: int

    def check(self, item: AccessRequestLedger) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestLedgerQuantityRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestLedger) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestLedgerCodeLengthRule:
    max_length: int

    def check(self, item: AccessRequestLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestLedgerValidator:
    """Runs every rule of a access request ledger."""

    rules: list[AccessRequestLedgerRule]

    def validate(self, item: AccessRequestLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_ledger_validator() -> AccessRequestLedgerValidator:
    return AccessRequestLedgerValidator(
        rules=[AccessRequestLedgerCodePrefixRule(prefix="REF"), AccessRequestLedgerAllowedCodeRule(allowed=["weighted", "manual"]), AccessRequestLedgerTitleLengthRule(max_length=3600), AccessRequestLedgerQuantityRangeRule(min=120, max=3600), AccessRequestLedgerCodeLengthRule(max_length=1000)],
    )


class AccessRequestLedgerStore(Protocol):
    """Keeps access request ledgers by code."""

    def find(self, code: str) -> AccessRequestLedger | None: ...

    def save(self, item: AccessRequestLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestLedger]: ...


@dataclass
class MemoryAccessRequestLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestLedger]
    order: list[str]

    def find(self, code: str) -> AccessRequestLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestLedger) -> None:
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

    def list(self) -> list[AccessRequestLedger]:
        out: list[AccessRequestLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_ledger_store() -> AccessRequestLedgerStore:
    return MemoryAccessRequestLedgerStore(items={}, order=[])


@dataclass
class CachedAccessRequestLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestLedgerStore
    entries: dict[str, AccessRequestLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestLedger]:
        return self.inner.list()


def new_cached_access_request_ledger_store(
    inner: MemoryAccessRequestLedgerStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestLedgerStore:
    return CachedAccessRequestLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestLedgerQuery:
    """Selects access request ledgers. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestLedger]) -> list[AccessRequestLedger]:
        matched: list[AccessRequestLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_ledgers(
    store: AccessRequestLedgerStore,
    query: AccessRequestLedgerQuery,
) -> list[AccessRequestLedger]:
    return query.apply(store.list())


class AccessRequestLedgerStep(Protocol):
    """One step of the access request ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestLedger, value: float) -> float: ...


@dataclass
class CapAccessRequestLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AccessRequestLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedAccessRequestLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AccessRequestLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AccessRequestLedgerCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: AccessRequestLedger, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class AccessRequestLedgerEngine:
    """Runs the access request ledger steps in order and keeps a trace of each."""

    steps: list[AccessRequestLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AccessRequestLedger) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[AccessRequestLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_access_request_ledger_engine(flags: Registry) -> AccessRequestLedgerEngine:
    return AccessRequestLedgerEngine(
        steps=[CapAccessRequestLedgerAdjuster(cap=25872.0), FlaggedAccessRequestLedgerAdjuster(flags=flags, flag="access-request-ledger-scheduled", percent=6.1), AccessRequestLedgerCapacityOffsetAdjuster(weight=1.4)],
        trace=[],
        floor=0.9,
        ceiling=3011.9,
    )


@dataclass
class AccessRequestLedgerReport:
    """Totals of access request ledgers by title."""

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


def build_access_request_ledger_report(
    title: str,
    items: list[AccessRequestLedger],
    clock: Clock,
) -> AccessRequestLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return AccessRequestLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AccessRequestLedgerDesk:
    """Moves access request ledgers through their life cycle and keeps a journal of what it did."""

    store: AccessRequestLedgerStore
    validator: AccessRequestLedgerValidator
    clock: Clock
    journal: list[str]
    engine: AccessRequestLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(AccessRequestLedgerStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AccessRequestLedgerStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request ledger {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_access_request_ledger_desk(
    store: AccessRequestLedgerStore,
    clock: Clock,
    flags: Registry,
) -> AccessRequestLedgerDesk:
    return AccessRequestLedgerDesk(
        store=store,
        validator=default_access_request_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_access_request_ledger_engine(flags),
    )


def access_request_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64460.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64460.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_access_request_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_access_request_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("access-request-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
