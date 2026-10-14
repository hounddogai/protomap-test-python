"""Capped purpose ledgers: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedPurposeLedgerStatus(StrEnum):
    """Where a capped purpose ledger is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedPurposeLedger:
    """The record of a capped purpose ledger and its current status."""

    code: str
    label: str
    currency: str
    external_ref: str
    expires_at: int
    status: CappedPurposeLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedPurposeLedgerStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedPurposeLedgerStatus) -> bool:
        match self.status:
            case CappedPurposeLedgerStatus.PROPOSED:
                match next_:
                    case CappedPurposeLedgerStatus.WITHDRAWN:
                        return True
                return False
            case CappedPurposeLedgerStatus.APPROVED:
                return next_ == CappedPurposeLedgerStatus.REJECTED or next_ == CappedPurposeLedgerStatus.WITHDRAWN
            case CappedPurposeLedgerStatus.REJECTED:
                return next_ == CappedPurposeLedgerStatus.WITHDRAWN
        return False

    def move_to(self, next_: CappedPurposeLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped purpose ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> CappedPurposeLedger:
        return CappedPurposeLedger(
            code=self.code,
            label=self.label,
            currency=self.currency,
            external_ref=self.external_ref,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_purpose_ledger(code: str, label: str) -> CappedPurposeLedger:
    """Starts a capped purpose ledger in status proposed."""
    return CappedPurposeLedger(
        code=code,
        label=label,
        currency="",
        external_ref="",
        expires_at=0,
        status=CappedPurposeLedgerStatus.PROPOSED,
    )


class CappedPurposeLedgerRule(Protocol):
    """A rule a capped purpose ledger must pass. Check returns its problems, or none."""

    def check(self, item: CappedPurposeLedger) -> list[str]: ...


@dataclass
class CappedPurposeLedgerExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedPurposeLedger) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class CappedPurposeLedgerCodeLengthRule:
    max_length: int

    def check(self, item: CappedPurposeLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedPurposeLedgerLabelLengthRule:
    max_length: int

    def check(self, item: CappedPurposeLedger) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedPurposeLedgerRequiredExternalRefRule:
    message: str

    def check(self, item: CappedPurposeLedger) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedPurposeLedgerCurrencyLengthRule:
    max_length: int

    def check(self, item: CappedPurposeLedger) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedPurposeLedgerCodePrefixRule:
    prefix: str

    def check(self, item: CappedPurposeLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedPurposeLedgerValidator:
    """Runs every rule of a capped purpose ledger."""

    rules: list[CappedPurposeLedgerRule]

    def validate(self, item: CappedPurposeLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedPurposeLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedPurposeLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_purpose_ledger_validator() -> CappedPurposeLedgerValidator:
    return CappedPurposeLedgerValidator(
        rules=[CappedPurposeLedgerExpiresAtRangeRule(min=32, max=1000), CappedPurposeLedgerCodeLengthRule(max_length=255), CappedPurposeLedgerLabelLengthRule(max_length=32), CappedPurposeLedgerRequiredExternalRefRule(message="capped purpose ledger needs this field"), CappedPurposeLedgerCurrencyLengthRule(max_length=1000), CappedPurposeLedgerCodePrefixRule(prefix="ACM")],
    )


class CappedPurposeLedgerStore(Protocol):
    """Keeps capped purpose ledgers by code."""

    def find(self, code: str) -> CappedPurposeLedger | None: ...

    def save(self, item: CappedPurposeLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedPurposeLedger]: ...


@dataclass
class MemoryCappedPurposeLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedPurposeLedger]
    order: list[str]

    def find(self, code: str) -> CappedPurposeLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedPurposeLedger) -> None:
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

    def list(self) -> list[CappedPurposeLedger]:
        out: list[CappedPurposeLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_purpose_ledger_store() -> CappedPurposeLedgerStore:
    return MemoryCappedPurposeLedgerStore(items={}, order=[])


@dataclass
class CachedCappedPurposeLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedPurposeLedgerStore
    entries: dict[str, CappedPurposeLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedPurposeLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedPurposeLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedPurposeLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedPurposeLedger]:
        return self.inner.list()


def new_cached_capped_purpose_ledger_store(
    inner: MemoryCappedPurposeLedgerStore,
    ttl: int,
    clock: Clock,
) -> CappedPurposeLedgerStore:
    return CachedCappedPurposeLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedPurposeLedgerQuery:
    """Selects capped purpose ledgers. Empty fields match all."""

    label: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedPurposeLedger) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedPurposeLedger]) -> list[CappedPurposeLedger]:
        matched: list[CappedPurposeLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_purpose_ledgers(
    store: CappedPurposeLedgerStore,
    query: CappedPurposeLedgerQuery,
) -> list[CappedPurposeLedger]:
    return query.apply(store.list())


class CappedPurposeLedgerAdjuster(Protocol):
    """One step of the capped purpose ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedPurposeLedger, value: float) -> float: ...


@dataclass
class LabelCappedPurposeLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CappedPurposeLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCappedPurposeLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedPurposeLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCappedPurposeLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedPurposeLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedPurposeLedgerExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: CappedPurposeLedger, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class CappedPurposeLedgerEngine:
    """Runs the capped purpose ledger steps in order and keeps a trace of each."""

    steps: list[CappedPurposeLedgerAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedPurposeLedger) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedPurposeLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_purpose_ledger_engine() -> CappedPurposeLedgerEngine:
    return CappedPurposeLedgerEngine(
        steps=[LabelCappedPurposeLedgerAdjuster(factors={"south": 0.77, "east": 1.12, "online": 1.34}), MinimumCappedPurposeLedgerAdjuster(minimum=45.2), PercentCappedPurposeLedgerAdjuster(percent=7.4), CappedPurposeLedgerExpiresAtOffsetAdjuster(weight=1.17)],
        trace=[],
        floor=0.1,
        ceiling=75150.7,
    )


@dataclass
class CappedPurposeLedgerReport:
    """Totals of capped purpose ledgers by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_capped_purpose_ledger_report(
    title: str,
    items: list[CappedPurposeLedger],
    clock: Clock,
) -> CappedPurposeLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return CappedPurposeLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedPurposeLedgerManager:
    """Moves capped purpose ledgers through their life cycle and keeps a journal of what it did."""

    store: CappedPurposeLedgerStore
    validator: CappedPurposeLedgerValidator
    clock: Clock
    journal: list[str]
    engine: CappedPurposeLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped purpose ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedPurposeLedgerStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped purpose ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedPurposeLedgerStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped purpose ledger {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_capped_purpose_ledger_manager(store: CappedPurposeLedgerStore, clock: Clock) -> CappedPurposeLedgerManager:
    return CappedPurposeLedgerManager(
        store=store,
        validator=default_capped_purpose_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_purpose_ledger_engine(),
    )


def capped_purpose_ledger_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def capped_purpose_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18144.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18144.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_purpose_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
