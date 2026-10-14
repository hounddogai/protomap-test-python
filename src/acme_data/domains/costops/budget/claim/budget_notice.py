"""Budget notices: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BudgetNoticeStatus(StrEnum):
    """Where a budget notice is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BudgetNotice:
    """The record of a budget notice and its current status."""

    code: str
    title: str
    locale: str
    segment: str
    cost: float
    status: BudgetNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetNoticeStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BudgetNoticeStatus) -> bool:
        match self.status:
            case BudgetNoticeStatus.PROPOSED:
                match next_:
                    case BudgetNoticeStatus.WITHDRAWN:
                        return True
                return False
            case BudgetNoticeStatus.APPROVED:
                match next_:
                    case BudgetNoticeStatus.REJECTED:
                        return True
                return False
            case BudgetNoticeStatus.REJECTED:
                return next_ == BudgetNoticeStatus.WITHDRAWN
        return False

    def move_to(self, next_: BudgetNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.cost

    def copy(self) -> BudgetNotice:
        return BudgetNotice(
            code=self.code,
            title=self.title,
            locale=self.locale,
            segment=self.segment,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_budget_notice(code: str, title: str) -> BudgetNotice:
    """Starts a budget notice in status proposed."""
    return BudgetNotice(code=code, title=title, locale="", segment="", cost=0.0, status=BudgetNoticeStatus.PROPOSED)


class BudgetNoticeRule(Protocol):
    """A rule a budget notice must pass. Check returns its problems, or none."""

    def check(self, item: BudgetNotice) -> list[str]: ...


@dataclass
class BudgetNoticeCodeLengthRule:
    max_length: int

    def check(self, item: BudgetNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetNoticeRequiredCodeRule:
    message: str

    def check(self, item: BudgetNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetNoticeRequiredSegmentRule:
    message: str

    def check(self, item: BudgetNotice) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetNoticeRequiredTitleRule:
    message: str

    def check(self, item: BudgetNotice) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetNoticeValidator:
    """Runs every rule of a budget notice."""

    rules: list[BudgetNoticeRule]

    def validate(self, item: BudgetNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BudgetNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_notice_validator() -> BudgetNoticeValidator:
    return BudgetNoticeValidator(
        rules=[BudgetNoticeCodeLengthRule(max_length=120), BudgetNoticeRequiredCodeRule(message="budget notice needs a value"), BudgetNoticeRequiredSegmentRule(message="budget notice needs an entry"), BudgetNoticeRequiredTitleRule(message="budget notice needs an entry")],
    )


class BudgetNoticeStore(Protocol):
    """Keeps budget notices by code."""

    def find(self, code: str) -> BudgetNotice | None: ...

    def save(self, item: BudgetNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetNotice]: ...


@dataclass
class MemoryBudgetNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetNotice]
    order: list[str]

    def find(self, code: str) -> BudgetNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetNotice) -> None:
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

    def list(self) -> list[BudgetNotice]:
        out: list[BudgetNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_notice_store() -> BudgetNoticeStore:
    return MemoryBudgetNoticeStore(items={}, order=[])


@dataclass
class CachedBudgetNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetNoticeStore
    entries: dict[str, BudgetNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetNotice]:
        return self.inner.list()


def new_cached_budget_notice_store(inner: MemoryBudgetNoticeStore, ttl: int, clock: Clock) -> BudgetNoticeStore:
    return CachedBudgetNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetNoticeQuery:
    """Selects budget notices. Empty fields match all."""

    locale: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetNotice) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetNotice]) -> list[BudgetNotice]:
        matched: list[BudgetNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_notices(store: BudgetNoticeStore, query: BudgetNoticeQuery) -> list[BudgetNotice]:
    return query.apply(store.list())


class BudgetNoticeFactor(Protocol):
    """One step of the budget notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetNotice, value: float) -> float: ...


@dataclass
class CapBudgetNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BudgetNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentBudgetNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BudgetNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BudgetNoticeCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: BudgetNotice, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class BudgetNoticeEngine:
    """Runs the budget notice steps in order and keeps a trace of each."""

    steps: list[BudgetNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BudgetNotice) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BudgetNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_budget_notice_engine() -> BudgetNoticeEngine:
    return BudgetNoticeEngine(
        steps=[CapBudgetNoticeAdjuster(cap=11356.0), PercentBudgetNoticeAdjuster(percent=21.6), BudgetNoticeCostOffsetAdjuster(weight=0.58)],
        trace=[],
        floor=1.5,
        ceiling=74670.2,
    )


@dataclass
class BudgetNoticeManager:
    """Moves budget notices through their life cycle and keeps a journal of what it did."""

    store: BudgetNoticeStore
    validator: BudgetNoticeValidator
    clock: Clock
    journal: list[str]
    engine: BudgetNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(BudgetNoticeStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BudgetNoticeStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget notice {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_budget_notice_manager(store: BudgetNoticeStore, clock: Clock) -> BudgetNoticeManager:
    return BudgetNoticeManager(
        store=store,
        validator=default_budget_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_budget_notice_engine(),
    )


def normalize_budget_notice_code(code: str) -> str:
    """Puts a budget notice code in its canonical BN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BN-"):
        return clean
    return f"BN-{clean.replace(' ', '-')}"


def probe_budget_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("budget-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def budget_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57767.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57767.0:
            break
        spent += amount
        accepted += 1
    return accepted


def budget_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
