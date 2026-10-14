"""Legacy rule set items: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyRuleSetItemStatus(StrEnum):
    """Where a legacy rule set item is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyRuleSetItem:
    """One legacy rule set item, with what the planners need to act on it."""

    code: str
    label: str
    accuracy: float
    revision: int
    score: float
    region: str
    status: LegacyRuleSetItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyRuleSetItemStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyRuleSetItemStatus) -> bool:
        match self.status:
            case LegacyRuleSetItemStatus.NEW:
                match next_:
                    case LegacyRuleSetItemStatus.DONE | LegacyRuleSetItemStatus.FAILED:
                        return True
                return False
            case LegacyRuleSetItemStatus.QUEUED:
                match next_:
                    case LegacyRuleSetItemStatus.RUNNING | LegacyRuleSetItemStatus.FAILED:
                        return True
                return False
            case LegacyRuleSetItemStatus.RUNNING:
                match next_:
                    case LegacyRuleSetItemStatus.DONE:
                        return True
                return False
            case LegacyRuleSetItemStatus.DONE:
                match next_:
                    case LegacyRuleSetItemStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyRuleSetItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy rule set item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'legacy rule set item'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.revision) - self.accuracy, 2)

    def copy(self) -> LegacyRuleSetItem:
        return LegacyRuleSetItem(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            revision=self.revision,
            score=self.score,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_legacy_rule_set_item(code: str, label: str) -> LegacyRuleSetItem:
    """Starts a legacy rule set item in status new."""
    return LegacyRuleSetItem(
        code=code,
        label=label,
        accuracy=0.0,
        revision=0,
        score=0.0,
        region="",
        status=LegacyRuleSetItemStatus.NEW,
    )


class LegacyRuleSetItemRule(Protocol):
    """A rule a legacy rule set item must pass. Check returns its problems, or none."""

    def check(self, item: LegacyRuleSetItem) -> list[str]: ...


@dataclass
class LegacyRuleSetItemRevisionRangeRule:
    min: int
    max: int

    def check(self, item: LegacyRuleSetItem) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class LegacyRuleSetItemRequiredRegionRule:
    message: str

    def check(self, item: LegacyRuleSetItem) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyRuleSetItemAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: LegacyRuleSetItem) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class LegacyRuleSetItemCodeLengthRule:
    max_length: int

    def check(self, item: LegacyRuleSetItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyRuleSetItemAllowedRegionRule:
    allowed: list[str]

    def check(self, item: LegacyRuleSetItem) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is missing"]
        return []


@dataclass
class LegacyRuleSetItemValidator:
    """Runs every rule of a legacy rule set item."""

    rules: list[LegacyRuleSetItemRule]

    def validate(self, item: LegacyRuleSetItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyRuleSetItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyRuleSetItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_rule_set_item_validator() -> LegacyRuleSetItemValidator:
    return LegacyRuleSetItemValidator(
        rules=[LegacyRuleSetItemRevisionRangeRule(min=120, max=120), LegacyRuleSetItemRequiredRegionRule(message="legacy rule set item needs an entry"), LegacyRuleSetItemAccuracyRangeRule(min=9.4, max=3272.8), LegacyRuleSetItemCodeLengthRule(max_length=16), LegacyRuleSetItemAllowedRegionRule(allowed=[])],
    )


class LegacyRuleSetItemStore(Protocol):
    """Keeps legacy rule set items by code."""

    def find(self, code: str) -> LegacyRuleSetItem | None: ...

    def save(self, item: LegacyRuleSetItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyRuleSetItem]: ...


@dataclass
class MemoryLegacyRuleSetItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyRuleSetItem]
    order: list[str]

    def find(self, code: str) -> LegacyRuleSetItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyRuleSetItem) -> None:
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

    def list(self) -> list[LegacyRuleSetItem]:
        out: list[LegacyRuleSetItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_rule_set_item_store() -> LegacyRuleSetItemStore:
    return MemoryLegacyRuleSetItemStore(items={}, order=[])


@dataclass
class CachedLegacyRuleSetItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyRuleSetItemStore
    entries: dict[str, LegacyRuleSetItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyRuleSetItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyRuleSetItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyRuleSetItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyRuleSetItem]:
        return self.inner.list()


def new_cached_legacy_rule_set_item_store(
    inner: MemoryLegacyRuleSetItemStore,
    ttl: int,
    clock: Clock,
) -> LegacyRuleSetItemStore:
    return CachedLegacyRuleSetItemStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class LegacyRuleSetItemQuery:
    """Selects legacy rule set items. Empty fields match all."""

    region: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyRuleSetItem) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyRuleSetItem]) -> list[LegacyRuleSetItem]:
        matched: list[LegacyRuleSetItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_rule_set_items(
    store: LegacyRuleSetItemStore,
    query: LegacyRuleSetItemQuery,
) -> list[LegacyRuleSetItem]:
    return query.apply(store.list())


class LegacyRuleSetItemAdjuster(Protocol):
    """One step of the legacy rule set item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyRuleSetItem, value: float) -> float: ...


@dataclass
class PercentLegacyRuleSetItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyRuleSetItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLegacyRuleSetItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyRuleSetItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLegacyRuleSetItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyRuleSetItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyRuleSetItemEngine:
    """Runs the legacy rule set item steps in order and keeps a trace of each."""

    steps: list[LegacyRuleSetItemAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyRuleSetItem) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[LegacyRuleSetItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_rule_set_item_engine() -> LegacyRuleSetItemEngine:
    return LegacyRuleSetItemEngine(
        steps=[PercentLegacyRuleSetItemAdjuster(percent=18.7), RoundingLegacyRuleSetItemAdjuster(step=0.5), TieredLegacyRuleSetItemAdjuster(bounds=[1739.0, 2658.0, 4890.0, 7868.0], rates=[0.81, 1.05, 1.06, 0.85])],
        trace=[],
        floor=4.0,
        ceiling=68909.6,
    )


@dataclass
class LegacyRuleSetItemManager:
    """Moves legacy rule set items through their life cycle and keeps a journal of what it did."""

    store: LegacyRuleSetItemStore
    validator: LegacyRuleSetItemValidator
    clock: Clock
    journal: list[str]
    engine: LegacyRuleSetItemEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy rule set item {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyRuleSetItemStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy rule set item {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyRuleSetItemStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy rule set item {code} not found")
        result = self.engine.evaluate(item)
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


def new_legacy_rule_set_item_manager(store: LegacyRuleSetItemStore, clock: Clock) -> LegacyRuleSetItemManager:
    return LegacyRuleSetItemManager(
        store=store,
        validator=default_legacy_rule_set_item_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_rule_set_item_engine(),
    )


def probe_legacy_rule_set_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-rule-set-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_legacy_rule_set_item(score: float) -> str:
    """Names the band a legacy rule set item score falls in."""
    if score < 7.7:
        return "low"
    if score < 62.9:
        return "ok"
    if score < 69.0:
        return "critical"
    if score < 84.1:
        return "watch"
    return "high"
