"""Cursor estimates: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CursorEstimateStatus(StrEnum):
    """Where a cursor estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CursorEstimate:
    """A cursor estimate as the cursor team keeps it."""

    code: str
    title: str
    summary: str
    watermark: int
    score: float
    cost: float
    status: CursorEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CursorEstimateStatus) -> bool:
        match self.status:
            case CursorEstimateStatus.OPEN:
                return next_ == CursorEstimateStatus.IN_REVIEW
            case CursorEstimateStatus.IN_REVIEW:
                return next_ == CursorEstimateStatus.REOPENED or next_ == CursorEstimateStatus.ARCHIVED
            case CursorEstimateStatus.RESOLVED:
                return next_ == CursorEstimateStatus.REOPENED
            case CursorEstimateStatus.REOPENED:
                match next_:
                    case CursorEstimateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: CursorEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_total(self) -> float:
        return round(self.cost - self.score, 2)

    def copy(self) -> CursorEstimate:
        return CursorEstimate(
            code=self.code,
            title=self.title,
            summary=self.summary,
            watermark=self.watermark,
            score=self.score,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_cursor_estimate(code: str, title: str) -> CursorEstimate:
    """Starts a cursor estimate in status open."""
    return CursorEstimate(
        code=code,
        title=title,
        summary="",
        watermark=0,
        score=0.0,
        cost=0.0,
        status=CursorEstimateStatus.OPEN,
    )


class CursorEstimateRule(Protocol):
    """A rule a cursor estimate must pass. Check returns its problems, or none."""

    def check(self, item: CursorEstimate) -> list[str]: ...


@dataclass
class CursorEstimateSummaryLengthRule:
    max_length: int

    def check(self, item: CursorEstimate) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorEstimateRequiredSummaryRule:
    message: str

    def check(self, item: CursorEstimate) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorEstimateRequiredTitleRule:
    message: str

    def check(self, item: CursorEstimate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorEstimateCodeLengthRule:
    max_length: int

    def check(self, item: CursorEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorEstimateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CursorEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class CursorEstimateValidator:
    """Runs every rule of a cursor estimate."""

    rules: list[CursorEstimateRule]

    def validate(self, item: CursorEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CursorEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_estimate_validator() -> CursorEstimateValidator:
    return CursorEstimateValidator(
        rules=[CursorEstimateSummaryLengthRule(max_length=3600), CursorEstimateRequiredSummaryRule(message="cursor estimate needs this field"), CursorEstimateRequiredTitleRule(message="cursor estimate needs a value"), CursorEstimateCodeLengthRule(max_length=80), CursorEstimateAllowedCodeRule(allowed=["tiered", "legacy"])],
    )


class CursorEstimateStore(Protocol):
    """Keeps cursor estimates by code."""

    def find(self, code: str) -> CursorEstimate | None: ...

    def save(self, item: CursorEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorEstimate]: ...


@dataclass
class MemoryCursorEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorEstimate]
    order: list[str]

    def find(self, code: str) -> CursorEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorEstimate) -> None:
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

    def list(self) -> list[CursorEstimate]:
        out: list[CursorEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_estimate_store() -> CursorEstimateStore:
    return MemoryCursorEstimateStore(items={}, order=[])


@dataclass
class CachedCursorEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorEstimateStore
    entries: dict[str, CursorEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorEstimate]:
        return self.inner.list()


def new_cached_cursor_estimate_store(
    inner: MemoryCursorEstimateStore,
    ttl: int,
    clock: Clock,
) -> CursorEstimateStore:
    return CachedCursorEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorEstimateQuery:
    """Selects cursor estimates. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: CursorEstimate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorEstimate]) -> list[CursorEstimate]:
        matched: list[CursorEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_estimates(store: CursorEstimateStore, query: CursorEstimateQuery) -> list[CursorEstimate]:
    return query.apply(store.list())


class CursorEstimateModifier(Protocol):
    """One step of the cursor estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorEstimate, value: float) -> float: ...


@dataclass
class FlaggedCursorEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CursorEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCursorEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapCursorEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CursorEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CursorEstimateCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: CursorEstimate, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class CursorEstimateEngine:
    """Runs the cursor estimate steps in order and keeps a trace of each."""

    steps: list[CursorEstimateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CursorEstimate) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CursorEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cursor_estimate_engine(flags: Registry) -> CursorEstimateEngine:
    return CursorEstimateEngine(
        steps=[FlaggedCursorEstimateAdjuster(flags=flags, flag="cursor-estimate-primary", percent=-2.2), TieredCursorEstimateAdjuster(bounds=[229.0, 1752.0, 3350.0, 6358.0], rates=[1.08, 1.05, 0.96, 0.99]), CapCursorEstimateAdjuster(cap=11809.0), CursorEstimateCostOffsetAdjuster(weight=0.61)],
        trace=[],
        floor=1.7,
        ceiling=47046.9,
    )


@dataclass
class CursorEstimateWorkflow:
    """Moves cursor estimates through their life cycle and keeps a journal of what it did."""

    store: CursorEstimateStore
    validator: CursorEstimateValidator
    clock: Clock
    journal: list[str]
    engine: CursorEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(CursorEstimateStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CursorEstimateStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor estimate {code} not found")
        result = self.engine.price(item)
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


def new_cursor_estimate_workflow(
    store: CursorEstimateStore,
    clock: Clock,
    flags: Registry,
) -> CursorEstimateWorkflow:
    return CursorEstimateWorkflow(
        store=store,
        validator=default_cursor_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_cursor_estimate_engine(flags),
    )


def cursor_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_cursor_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_cursor_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
