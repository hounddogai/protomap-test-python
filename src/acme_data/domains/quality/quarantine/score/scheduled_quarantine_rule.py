"""Scheduled quarantine rules: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledQuarantineRuleStatus(StrEnum):
    """Where a scheduled quarantine rule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledQuarantineRule:
    """The record of a scheduled quarantine rule and its current status."""

    code: str
    title: str
    margin: float
    expires_at: int
    window_days: int
    column: str
    status: ScheduledQuarantineRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledQuarantineRuleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledQuarantineRuleStatus) -> bool:
        match self.status:
            case ScheduledQuarantineRuleStatus.REQUESTED:
                match next_:
                    case ScheduledQuarantineRuleStatus.GRANTED:
                        return True
                return False
            case ScheduledQuarantineRuleStatus.GRANTED:
                match next_:
                    case ScheduledQuarantineRuleStatus.REVOKED | ScheduledQuarantineRuleStatus.EXPIRED:
                        return True
                return False
            case ScheduledQuarantineRuleStatus.REVOKED:
                return next_ == ScheduledQuarantineRuleStatus.EXPIRED
        return False

    def move_to(self, next_: ScheduledQuarantineRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled quarantine rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled quarantine rule'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.expires_at) - float(self.window_days), 2)

    def copy(self) -> ScheduledQuarantineRule:
        return ScheduledQuarantineRule(
            code=self.code,
            title=self.title,
            margin=self.margin,
            expires_at=self.expires_at,
            window_days=self.window_days,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_quarantine_rule(code: str, title: str) -> ScheduledQuarantineRule:
    """Starts a scheduled quarantine rule in status requested."""
    return ScheduledQuarantineRule(
        code=code,
        title=title,
        margin=0.0,
        expires_at=0,
        window_days=0,
        column="",
        status=ScheduledQuarantineRuleStatus.REQUESTED,
    )


class ScheduledQuarantineRuleRule(Protocol):
    """A rule a scheduled quarantine rule must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledQuarantineRule) -> list[str]: ...


@dataclass
class ScheduledQuarantineRuleTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledQuarantineRule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledQuarantineRuleCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledQuarantineRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledQuarantineRuleRequiredColumnRule:
    message: str

    def check(self, item: ScheduledQuarantineRule) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledQuarantineRuleCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledQuarantineRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledQuarantineRuleValidator:
    """Runs every rule of a scheduled quarantine rule."""

    rules: list[ScheduledQuarantineRuleRule]

    def validate(self, item: ScheduledQuarantineRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledQuarantineRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledQuarantineRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_quarantine_rule_validator() -> ScheduledQuarantineRuleValidator:
    return ScheduledQuarantineRuleValidator(
        rules=[ScheduledQuarantineRuleTitleLengthRule(max_length=3600), ScheduledQuarantineRuleCodeLengthRule(max_length=80), ScheduledQuarantineRuleRequiredColumnRule(message="scheduled quarantine rule needs an entry"), ScheduledQuarantineRuleCodePrefixRule(prefix="Q")],
    )


class ScheduledQuarantineRuleStore(Protocol):
    """Keeps scheduled quarantine rules by code."""

    def find(self, code: str) -> ScheduledQuarantineRule | None: ...

    def save(self, item: ScheduledQuarantineRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledQuarantineRule]: ...


@dataclass
class MemoryScheduledQuarantineRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledQuarantineRule]
    order: list[str]

    def find(self, code: str) -> ScheduledQuarantineRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledQuarantineRule) -> None:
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

    def list(self) -> list[ScheduledQuarantineRule]:
        out: list[ScheduledQuarantineRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_quarantine_rule_store() -> ScheduledQuarantineRuleStore:
    return MemoryScheduledQuarantineRuleStore(items={}, order=[])


@dataclass
class CachedScheduledQuarantineRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledQuarantineRuleStore
    entries: dict[str, ScheduledQuarantineRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledQuarantineRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledQuarantineRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledQuarantineRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledQuarantineRule]:
        return self.inner.list()


def new_cached_scheduled_quarantine_rule_store(
    inner: MemoryScheduledQuarantineRuleStore,
    ttl: int,
    clock: Clock,
) -> ScheduledQuarantineRuleStore:
    return CachedScheduledQuarantineRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledQuarantineRuleQuery:
    """Selects scheduled quarantine rules. Empty fields match all."""

    title: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledQuarantineRule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledQuarantineRule]) -> list[ScheduledQuarantineRule]:
        matched: list[ScheduledQuarantineRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_quarantine_rules(
    store: ScheduledQuarantineRuleStore,
    query: ScheduledQuarantineRuleQuery,
) -> list[ScheduledQuarantineRule]:
    return query.apply(store.list())


class ScheduledQuarantineRuleFactor(Protocol):
    """One step of the scheduled quarantine rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledQuarantineRule, value: float) -> float: ...


@dataclass
class ScheduledQuarantineRuleMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: ScheduledQuarantineRule, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class CapScheduledQuarantineRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledQuarantineRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedScheduledQuarantineRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledQuarantineRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledQuarantineRuleEngine:
    """Runs the scheduled quarantine rule steps in order and keeps a trace of each."""

    steps: list[ScheduledQuarantineRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledQuarantineRule) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledQuarantineRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_quarantine_rule_engine(flags: Registry) -> ScheduledQuarantineRuleEngine:
    return ScheduledQuarantineRuleEngine(
        steps=[ScheduledQuarantineRuleMarginOffsetAdjuster(weight=0.7), CapScheduledQuarantineRuleAdjuster(cap=6430.0), FlaggedScheduledQuarantineRuleAdjuster(flags=flags, flag="scheduled-quarantine-rule-strict", percent=-6.3)],
        trace=[],
        floor=2.1,
        ceiling=63539.6,
    )


@dataclass
class ScheduledQuarantineRuleReport:
    """Totals of scheduled quarantine rules by title."""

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


def build_scheduled_quarantine_rule_report(
    title: str,
    items: list[ScheduledQuarantineRule],
    clock: Clock,
) -> ScheduledQuarantineRuleReport:
    groups: dict[str, list[ScheduledQuarantineRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledQuarantineRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return ScheduledQuarantineRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledQuarantineRuleDesk:
    """Moves scheduled quarantine rules through their life cycle and keeps a journal of what it did."""

    store: ScheduledQuarantineRuleStore
    validator: ScheduledQuarantineRuleValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledQuarantineRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled quarantine rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledQuarantineRuleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled quarantine rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledQuarantineRuleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled quarantine rule {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_scheduled_quarantine_rule_desk(
    store: ScheduledQuarantineRuleStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledQuarantineRuleDesk:
    return ScheduledQuarantineRuleDesk(
        store=store,
        validator=default_scheduled_quarantine_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_quarantine_rule_engine(flags),
    )


def scheduled_quarantine_rule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_scheduled_quarantine_rule(score: float) -> str:
    """Names the band a scheduled quarantine rule score falls in."""
    if score < 1.8:
        return "high"
    if score < 95.8:
        return "low"
    return "elevated"


def scheduled_quarantine_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26923.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26923.0:
            break
        spent += amount
        accepted += 1
    return accepted
