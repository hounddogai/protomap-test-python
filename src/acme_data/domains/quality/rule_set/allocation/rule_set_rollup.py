"""Rule set rollups: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class RuleSetRollupStatus(StrEnum):
    """Where a rule set rollup is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RuleSetRollup:
    """A rule set rollup as the rule set team keeps it."""

    code: str
    label: str
    row_count: int
    drift: float
    name: str
    version: int
    ceiling: float
    budget: float
    active: bool
    status: RuleSetRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetRollupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RuleSetRollupStatus) -> bool:
        match self.status:
            case RuleSetRollupStatus.CREATED:
                match next_:
                    case RuleSetRollupStatus.RETIRED:
                        return True
                return False
            case RuleSetRollupStatus.VALIDATED:
                return next_ == RuleSetRollupStatus.PUBLISHED or next_ == RuleSetRollupStatus.RETIRED
            case RuleSetRollupStatus.PUBLISHED:
                match next_:
                    case RuleSetRollupStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RuleSetRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'rule set rollup'} {self.code}"

    def projected_value(self) -> float:
        return round(self.drift * self.budget, 2)

    def copy(self) -> RuleSetRollup:
        return RuleSetRollup(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            drift=self.drift,
            name=self.name,
            version=self.version,
            ceiling=self.ceiling,
            budget=self.budget,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rule_set_rollup(code: str, label: str) -> RuleSetRollup:
    """Starts a rule set rollup in status created."""
    return RuleSetRollup(
        code=code,
        label=label,
        row_count=0,
        drift=0.0,
        name="",
        version=0,
        ceiling=0.0,
        budget=0.0,
        active=False,
        status=RuleSetRollupStatus.CREATED,
    )


class RuleSetRollupRule(Protocol):
    """A rule a rule set rollup must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetRollup) -> list[str]: ...


@dataclass
class RuleSetRollupDriftRangeRule:
    min: float
    max: float

    def check(self, item: RuleSetRollup) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class RuleSetRollupLabelLengthRule:
    max_length: int

    def check(self, item: RuleSetRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetRollupVersionRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetRollup) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class RuleSetRollupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RuleSetRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class RuleSetRollupValidator:
    """Runs every rule of a rule set rollup."""

    rules: list[RuleSetRollupRule]

    def validate(self, item: RuleSetRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_rollup_validator() -> RuleSetRollupValidator:
    return RuleSetRollupValidator(
        rules=[RuleSetRollupDriftRangeRule(min=1.3, max=3342.4), RuleSetRollupLabelLengthRule(max_length=64), RuleSetRollupVersionRangeRule(min=3600, max=86400), RuleSetRollupAllowedCodeRule(allowed=["tiered", "fallback", "primary"])],
    )


class RuleSetRollupStore(Protocol):
    """Keeps rule set rollups by code."""

    def find(self, code: str) -> RuleSetRollup | None: ...

    def save(self, item: RuleSetRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetRollup]: ...


@dataclass
class MemoryRuleSetRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetRollup]
    order: list[str]

    def find(self, code: str) -> RuleSetRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetRollup) -> None:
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

    def list(self) -> list[RuleSetRollup]:
        out: list[RuleSetRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_rollup_store() -> RuleSetRollupStore:
    return MemoryRuleSetRollupStore(items={}, order=[])


@dataclass
class CachedRuleSetRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetRollupStore
    entries: dict[str, RuleSetRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetRollup]:
        return self.inner.list()


def new_cached_rule_set_rollup_store(inner: MemoryRuleSetRollupStore, ttl: int, clock: Clock) -> RuleSetRollupStore:
    return CachedRuleSetRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetRollupQuery:
    """Selects rule set rollups. Empty fields match all."""

    label: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetRollup]) -> list[RuleSetRollup]:
        matched: list[RuleSetRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_rollups(store: RuleSetRollupStore, query: RuleSetRollupQuery) -> list[RuleSetRollup]:
    return query.apply(store.list())


class RuleSetRollupStep(Protocol):
    """One step of the rule set rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetRollup, value: float) -> float: ...


@dataclass
class TieredRuleSetRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RuleSetRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRuleSetRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RuleSetRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRuleSetRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RuleSetRollupDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: RuleSetRollup, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class RuleSetRollupEngine:
    """Runs the rule set rollup steps in order and keeps a trace of each."""

    steps: list[RuleSetRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RuleSetRollup) -> float:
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

    def evaluate_all(self, items: list[RuleSetRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rule_set_rollup_engine() -> RuleSetRollupEngine:
    return RuleSetRollupEngine(
        steps=[TieredRuleSetRollupAdjuster(bounds=[630.0, 3568.0], rates=[0.9, 0.83]), PercentRuleSetRollupAdjuster(percent=22.5), CapRuleSetRollupAdjuster(cap=11270.0), RuleSetRollupDriftOffsetAdjuster(weight=0.12)],
        trace=[],
        floor=1.5,
        ceiling=12877.1,
    )


@dataclass
class RuleSetRollupView:
    """How screens and exports show a rule set rollup."""

    code_text: str
    label: str
    row_count: str
    drift: str
    name: str
    version: str
    ceiling: str
    budget: str
    active: str
    status_label: str


def to_rule_set_rollup_view(item: RuleSetRollup) -> RuleSetRollupView:
    return RuleSetRollupView(
        code_text=truncate(item.code, 64),
        label=item.label,
        row_count=str(item.row_count),
        drift=format(item.drift, ".2f"),
        name=item.name,
        version=str(item.version),
        ceiling=format(item.ceiling, ".2f"),
        budget=format(item.budget, ".2f"),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_rollup_views(items: list[RuleSetRollup]) -> list[RuleSetRollupView]:
    views: list[RuleSetRollupView] = []
    for item in items:
        views.append(to_rule_set_rollup_view(item))
    return views


def sum_rule_set_rollup_view(view: RuleSetRollupView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_drift = float(view.drift)
    parsed_version = int(view.version)
    return float(parsed_row_count) + parsed_drift + float(parsed_version)


@dataclass
class RuleSetRollupManager:
    """Moves rule set rollups through their life cycle and keeps a journal of what it did."""

    store: RuleSetRollupStore
    validator: RuleSetRollupValidator
    clock: Clock
    journal: list[str]
    engine: RuleSetRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(RuleSetRollupStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RuleSetRollupStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set rollup {code} not found")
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


def new_rule_set_rollup_manager(store: RuleSetRollupStore, clock: Clock) -> RuleSetRollupManager:
    return RuleSetRollupManager(
        store=store,
        validator=default_rule_set_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_rule_set_rollup_engine(),
    )


def rule_set_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rule_set_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98577.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98577.0:
            break
        spent += amount
        accepted += 1
    return accepted
