"""Legacy check run windows: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.template.expectation_proposal import (
    ExpectationProposal,
    expectation_proposal_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyCheckRunWindowStatus(StrEnum):
    """Where a legacy check run window is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyCheckRunWindow:
    """One legacy check run window, with what the planners need to act on it."""

    code: str
    name: str
    margin: float
    region: str
    ratio: float
    source: str
    ceiling: float
    rate: float
    status: LegacyCheckRunWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCheckRunWindowStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyCheckRunWindowStatus) -> bool:
        match self.status:
            case LegacyCheckRunWindowStatus.OPEN:
                match next_:
                    case LegacyCheckRunWindowStatus.RESOLVED | LegacyCheckRunWindowStatus.REOPENED:
                        return True
                return False
            case LegacyCheckRunWindowStatus.IN_REVIEW:
                return next_ == LegacyCheckRunWindowStatus.REOPENED
            case LegacyCheckRunWindowStatus.RESOLVED:
                return next_ == LegacyCheckRunWindowStatus.ARCHIVED
            case LegacyCheckRunWindowStatus.REOPENED:
                match next_:
                    case LegacyCheckRunWindowStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyCheckRunWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy check run window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_load(self) -> float:
        return round(self.ceiling + self.rate, 2)

    def copy(self) -> LegacyCheckRunWindow:
        return LegacyCheckRunWindow(
            code=self.code,
            name=self.name,
            margin=self.margin,
            region=self.region,
            ratio=self.ratio,
            source=self.source,
            ceiling=self.ceiling,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_legacy_check_run_window(code: str, name: str) -> LegacyCheckRunWindow:
    """Starts a legacy check run window in status open."""
    return LegacyCheckRunWindow(
        code=code,
        name=name,
        margin=0.0,
        region="",
        ratio=0.0,
        source="",
        ceiling=0.0,
        rate=0.0,
        status=LegacyCheckRunWindowStatus.OPEN,
    )


class LegacyCheckRunWindowRule(Protocol):
    """A rule a legacy check run window must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCheckRunWindow) -> list[str]: ...


@dataclass
class LegacyCheckRunWindowRequiredSourceRule:
    message: str

    def check(self, item: LegacyCheckRunWindow) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCheckRunWindowCeilingRangeRule:
    min: float
    max: float

    def check(self, item: LegacyCheckRunWindow) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyCheckRunWindowRegionLengthRule:
    max_length: int

    def check(self, item: LegacyCheckRunWindow) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCheckRunWindowCodeLengthRule:
    max_length: int

    def check(self, item: LegacyCheckRunWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCheckRunWindowNameLengthRule:
    max_length: int

    def check(self, item: LegacyCheckRunWindow) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCheckRunWindowSourceLengthRule:
    max_length: int

    def check(self, item: LegacyCheckRunWindow) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCheckRunWindowValidator:
    """Runs every rule of a legacy check run window."""

    rules: list[LegacyCheckRunWindowRule]

    def validate(self, item: LegacyCheckRunWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyCheckRunWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCheckRunWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_check_run_window_validator() -> LegacyCheckRunWindowValidator:
    return LegacyCheckRunWindowValidator(
        rules=[LegacyCheckRunWindowRequiredSourceRule(message="legacy check run window needs this field"), LegacyCheckRunWindowCeilingRangeRule(min=7.9, max=1010.0), LegacyCheckRunWindowRegionLengthRule(max_length=255), LegacyCheckRunWindowCodeLengthRule(max_length=80), LegacyCheckRunWindowNameLengthRule(max_length=3600), LegacyCheckRunWindowSourceLengthRule(max_length=3600)],
    )


class LegacyCheckRunWindowStore(Protocol):
    """Keeps legacy check run windows by code."""

    def find(self, code: str) -> LegacyCheckRunWindow | None: ...

    def save(self, item: LegacyCheckRunWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyCheckRunWindow]: ...


@dataclass
class MemoryLegacyCheckRunWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyCheckRunWindow]
    order: list[str]

    def find(self, code: str) -> LegacyCheckRunWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyCheckRunWindow) -> None:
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

    def list(self) -> list[LegacyCheckRunWindow]:
        out: list[LegacyCheckRunWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_check_run_window_store() -> LegacyCheckRunWindowStore:
    return MemoryLegacyCheckRunWindowStore(items={}, order=[])


@dataclass
class CachedLegacyCheckRunWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyCheckRunWindowStore
    entries: dict[str, LegacyCheckRunWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyCheckRunWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyCheckRunWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyCheckRunWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyCheckRunWindow]:
        return self.inner.list()


def new_cached_legacy_check_run_window_store(
    inner: MemoryLegacyCheckRunWindowStore,
    ttl: int,
    clock: Clock,
) -> LegacyCheckRunWindowStore:
    return CachedLegacyCheckRunWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyCheckRunWindowQuery:
    """Selects legacy check run windows. Empty fields match all."""

    region: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyCheckRunWindow) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyCheckRunWindow]) -> list[LegacyCheckRunWindow]:
        matched: list[LegacyCheckRunWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_check_run_windows(
    store: LegacyCheckRunWindowStore,
    query: LegacyCheckRunWindowQuery,
) -> list[LegacyCheckRunWindow]:
    return query.apply(store.list())


class LegacyCheckRunWindowAdjuster(Protocol):
    """One step of the legacy check run window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyCheckRunWindow, value: float) -> float: ...


@dataclass
class LegacyCheckRunWindowRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: LegacyCheckRunWindow, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class PercentLegacyCheckRunWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyCheckRunWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLegacyCheckRunWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyCheckRunWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyCheckRunWindowEngine:
    """Runs the legacy check run window steps in order and keeps a trace of each."""

    steps: list[LegacyCheckRunWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyCheckRunWindow) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyCheckRunWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_check_run_window_engine() -> LegacyCheckRunWindowEngine:
    return LegacyCheckRunWindowEngine(
        steps=[LegacyCheckRunWindowRateOffsetAdjuster(weight=0.13), PercentLegacyCheckRunWindowAdjuster(percent=-0.4), RoundingLegacyCheckRunWindowAdjuster(step=0.5)],
        trace=[],
        floor=1.4,
        ceiling=2203.2,
    )


@dataclass
class LegacyCheckRunWindowService:
    """Moves legacy check run windows through their life cycle and keeps a journal of what it did."""

    store: LegacyCheckRunWindowStore
    validator: LegacyCheckRunWindowValidator
    clock: Clock
    journal: list[str]
    engine: LegacyCheckRunWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy check run window {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyCheckRunWindowStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy check run window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyCheckRunWindowStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy check run window {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_legacy_check_run_window_service(
    store: LegacyCheckRunWindowStore,
    clock: Clock,
) -> LegacyCheckRunWindowService:
    return LegacyCheckRunWindowService(
        store=store,
        validator=default_legacy_check_run_window_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_check_run_window_engine(),
    )


def legacy_check_run_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78045.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78045.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_legacy_check_run_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-check-run-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_legacy_check_run_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_check_run_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def summarize_expectation_proposals_for_window(items: list[ExpectationProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_legacy_check_run_windows_from_proposal(items: list[ExpectationProposal]) -> list[LegacyCheckRunWindow]:
    out: list[LegacyCheckRunWindow] = []
    for item in items:
        derived = new_legacy_check_run_window(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_legacy_check_run_window(item: LegacyCheckRunWindow) -> str:
    return expectation_proposal_bucket(item.adjusted_load())
