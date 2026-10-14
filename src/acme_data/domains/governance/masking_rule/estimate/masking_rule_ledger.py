"""Masking rule ledgers: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.audit_review.audit_schedule import normalize_audit_schedule_code
from acme_data.domains.governance.audit.audit_review.weighted_audit_review import WeightedAuditReview
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class MaskingRuleLedgerStatus(StrEnum):
    """Where a masking rule ledger is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MaskingRuleLedger:
    """One masking rule ledger, with what the planners need to act on it."""

    code: str
    title: str
    channel: str
    visible: bool
    notes: str
    threshold: float
    cost: float
    maximum: float
    priority: int
    status: MaskingRuleLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleLedgerStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleLedgerStatus) -> bool:
        match self.status:
            case MaskingRuleLedgerStatus.REQUESTED:
                match next_:
                    case MaskingRuleLedgerStatus.EXPIRED:
                        return True
                return False
            case MaskingRuleLedgerStatus.GRANTED:
                return next_ == MaskingRuleLedgerStatus.REVOKED
            case MaskingRuleLedgerStatus.REVOKED:
                match next_:
                    case MaskingRuleLedgerStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MaskingRuleLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_exposure(self) -> float:
        return round(self.cost - float(self.priority), 2)

    def copy(self) -> MaskingRuleLedger:
        return MaskingRuleLedger(
            code=self.code,
            title=self.title,
            channel=self.channel,
            visible=self.visible,
            notes=self.notes,
            threshold=self.threshold,
            cost=self.cost,
            maximum=self.maximum,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_masking_rule_ledger(code: str, title: str) -> MaskingRuleLedger:
    """Starts a masking rule ledger in status requested."""
    return MaskingRuleLedger(
        code=code,
        title=title,
        channel="",
        visible=False,
        notes="",
        threshold=0.0,
        cost=0.0,
        maximum=0.0,
        priority=0,
        status=MaskingRuleLedgerStatus.REQUESTED,
    )


class MaskingRuleLedgerRule(Protocol):
    """A rule a masking rule ledger must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleLedger) -> list[str]: ...


@dataclass
class MaskingRuleLedgerVisibleGuardRule:
    limit: float

    def check(self, item: MaskingRuleLedger) -> list[str]:
        if item.visible and item.threshold > self.limit:
            return [f"threshold {item.threshold} exceeds {self.limit} while visible"]
        return []


@dataclass
class MaskingRuleLedgerCodePrefixRule:
    prefix: str

    def check(self, item: MaskingRuleLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MaskingRuleLedgerRequiredTitleRule:
    message: str

    def check(self, item: MaskingRuleLedger) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleLedgerRequiredChannelRule:
    message: str

    def check(self, item: MaskingRuleLedger) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleLedgerPriorityRangeRule:
    min: int
    max: int

    def check(self, item: MaskingRuleLedger) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRuleLedgerValidator:
    """Runs every rule of a masking rule ledger."""

    rules: list[MaskingRuleLedgerRule]

    def validate(self, item: MaskingRuleLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MaskingRuleLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_ledger_validator() -> MaskingRuleLedgerValidator:
    return MaskingRuleLedgerValidator(
        rules=[MaskingRuleLedgerVisibleGuardRule(limit=7.3), MaskingRuleLedgerCodePrefixRule(prefix="ACM"), MaskingRuleLedgerRequiredTitleRule(message="masking rule ledger needs this field"), MaskingRuleLedgerRequiredChannelRule(message="masking rule ledger needs an entry"), MaskingRuleLedgerPriorityRangeRule(min=16, max=32)],
    )


class MaskingRuleLedgerStore(Protocol):
    """Keeps masking rule ledgers by code."""

    def find(self, code: str) -> MaskingRuleLedger | None: ...

    def save(self, item: MaskingRuleLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleLedger]: ...


@dataclass
class MemoryMaskingRuleLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleLedger]
    order: list[str]

    def find(self, code: str) -> MaskingRuleLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleLedger) -> None:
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

    def list(self) -> list[MaskingRuleLedger]:
        out: list[MaskingRuleLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_ledger_store() -> MaskingRuleLedgerStore:
    return MemoryMaskingRuleLedgerStore(items={}, order=[])


@dataclass
class CachedMaskingRuleLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleLedgerStore
    entries: dict[str, MaskingRuleLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleLedger]:
        return self.inner.list()


def new_cached_masking_rule_ledger_store(
    inner: MemoryMaskingRuleLedgerStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleLedgerStore:
    return CachedMaskingRuleLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MaskingRuleLedgerQuery:
    """Selects masking rule ledgers. Empty fields match all."""

    channel: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleLedger) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleLedger]) -> list[MaskingRuleLedger]:
        matched: list[MaskingRuleLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_ledgers(
    store: MaskingRuleLedgerStore,
    query: MaskingRuleLedgerQuery,
) -> list[MaskingRuleLedger]:
    return query.apply(store.list())


class MaskingRuleLedgerFactor(Protocol):
    """One step of the masking rule ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleLedger, value: float) -> float: ...


@dataclass
class CapMaskingRuleLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MaskingRuleLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MaskingRuleLedgerPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: MaskingRuleLedger, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class PercentMaskingRuleLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MaskingRuleLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredMaskingRuleLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MaskingRuleLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedMaskingRuleLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MaskingRuleLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumMaskingRuleLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MaskingRuleLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class MaskingRuleLedgerEngine:
    """Runs the masking rule ledger steps in order and keeps a trace of each."""

    steps: list[MaskingRuleLedgerFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MaskingRuleLedger) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MaskingRuleLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_masking_rule_ledger_engine(flags: Registry) -> MaskingRuleLedgerEngine:
    return MaskingRuleLedgerEngine(
        steps=[CapMaskingRuleLedgerAdjuster(cap=22898.0), MaskingRuleLedgerPriorityOffsetAdjuster(weight=0.96), PercentMaskingRuleLedgerAdjuster(percent=-7.4), TieredMaskingRuleLedgerAdjuster(bounds=[2031.0, 2466.0, 2737.0, 8704.0], rates=[0.9, 1.09, 1.07, 1.02]), FlaggedMaskingRuleLedgerAdjuster(flags=flags, flag="masking-rule-ledger-tiered", percent=4.3), MinimumMaskingRuleLedgerAdjuster(minimum=16.8)],
        trace=[],
        floor=4.9,
        ceiling=40912.4,
    )


@dataclass
class MaskingRuleLedgerCoordinator:
    """Moves masking rule ledgers through their life cycle and keeps a journal of what it did."""

    store: MaskingRuleLedgerStore
    validator: MaskingRuleLedgerValidator
    clock: Clock
    journal: list[str]
    engine: MaskingRuleLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(MaskingRuleLedgerStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MaskingRuleLedgerStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule ledger {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_masking_rule_ledger_coordinator(
    store: MaskingRuleLedgerStore,
    clock: Clock,
    flags: Registry,
) -> MaskingRuleLedgerCoordinator:
    return MaskingRuleLedgerCoordinator(
        store=store,
        validator=default_masking_rule_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_masking_rule_ledger_engine(flags),
    )


def masking_rule_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74900.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74900.0:
            break
        spent += amount
        accepted += 1
    return accepted


def masking_rule_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def masking_rule_ledger_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_masking_rule_ledger(score: float) -> str:
    """Names the band a masking rule ledger score falls in."""
    if score < 35.3:
        return "watch"
    if score < 48.8:
        return "ok"
    if score < 73.1:
        return "minimal"
    if score < 90.9:
        return "medium"
    return "low"


def summarize_weighted_audit_reviews_for_ledger(items: list[WeightedAuditReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_masking_rule_ledgers_from_review(items: list[WeightedAuditReview]) -> list[MaskingRuleLedger]:
    out: list[MaskingRuleLedger] = []
    for item in items:
        derived = new_masking_rule_ledger(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def balance_masking_rule_ledger(item: MaskingRuleLedger) -> str:
    return normalize_audit_schedule_code(item.code)
