"""Tiered cell run rules: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TieredCellRunRuleStatus(StrEnum):
    """Where a tiered cell run rule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredCellRunRule:
    """A tiered cell run rule as the cell run team keeps it."""

    code: str
    title: str
    margin: float
    rate: float
    maximum: float
    owner_team: str
    visible: bool
    revision: int
    amount: float
    status: TieredCellRunRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredCellRunRuleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredCellRunRuleStatus) -> bool:
        match self.status:
            case TieredCellRunRuleStatus.DRAFT:
                return next_ == TieredCellRunRuleStatus.PENDING or next_ == TieredCellRunRuleStatus.ACTIVE
            case TieredCellRunRuleStatus.PENDING:
                return next_ == TieredCellRunRuleStatus.SUSPENDED
            case TieredCellRunRuleStatus.ACTIVE:
                match next_:
                    case TieredCellRunRuleStatus.CLOSED:
                        return True
                return False
            case TieredCellRunRuleStatus.SUSPENDED:
                return next_ == TieredCellRunRuleStatus.CLOSED
        return False

    def move_to(self, next_: TieredCellRunRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered cell run rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_exposure(self) -> float:
        return round(self.maximum + self.rate, 2)

    def copy(self) -> TieredCellRunRule:
        return TieredCellRunRule(
            code=self.code,
            title=self.title,
            margin=self.margin,
            rate=self.rate,
            maximum=self.maximum,
            owner_team=self.owner_team,
            visible=self.visible,
            revision=self.revision,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tiered_cell_run_rule(code: str, title: str) -> TieredCellRunRule:
    """Starts a tiered cell run rule in status draft."""
    return TieredCellRunRule(
        code=code,
        title=title,
        margin=0.0,
        rate=0.0,
        maximum=0.0,
        owner_team="",
        visible=False,
        revision=0,
        amount=0.0,
        status=TieredCellRunRuleStatus.DRAFT,
    )


class TieredCellRunRuleRule(Protocol):
    """A rule a tiered cell run rule must pass. Check returns its problems, or none."""

    def check(self, item: TieredCellRunRule) -> list[str]: ...


@dataclass
class TieredCellRunRuleTitleLengthRule:
    max_length: int

    def check(self, item: TieredCellRunRule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredCellRunRuleRateRangeRule:
    min: float
    max: float

    def check(self, item: TieredCellRunRule) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class TieredCellRunRuleRevisionRangeRule:
    min: int
    max: int

    def check(self, item: TieredCellRunRule) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class TieredCellRunRuleMaximumRangeRule:
    min: float
    max: float

    def check(self, item: TieredCellRunRule) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class TieredCellRunRuleCodePrefixRule:
    prefix: str

    def check(self, item: TieredCellRunRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredCellRunRuleRequiredTitleRule:
    message: str

    def check(self, item: TieredCellRunRule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCellRunRuleValidator:
    """Runs every rule of a tiered cell run rule."""

    rules: list[TieredCellRunRuleRule]

    def validate(self, item: TieredCellRunRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredCellRunRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredCellRunRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_cell_run_rule_validator() -> TieredCellRunRuleValidator:
    return TieredCellRunRuleValidator(
        rules=[TieredCellRunRuleTitleLengthRule(max_length=1000), TieredCellRunRuleRateRangeRule(min=7.9, max=2048.2), TieredCellRunRuleRevisionRangeRule(min=64, max=255), TieredCellRunRuleMaximumRangeRule(min=2.5, max=3962.3), TieredCellRunRuleCodePrefixRule(prefix="OPS"), TieredCellRunRuleRequiredTitleRule(message="tiered cell run rule needs this field")],
    )


class TieredCellRunRuleStore(Protocol):
    """Keeps tiered cell run rules by code."""

    def find(self, code: str) -> TieredCellRunRule | None: ...

    def save(self, item: TieredCellRunRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredCellRunRule]: ...


@dataclass
class MemoryTieredCellRunRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredCellRunRule]
    order: list[str]

    def find(self, code: str) -> TieredCellRunRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredCellRunRule) -> None:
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

    def list(self) -> list[TieredCellRunRule]:
        out: list[TieredCellRunRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_cell_run_rule_store() -> TieredCellRunRuleStore:
    return MemoryTieredCellRunRuleStore(items={}, order=[])


@dataclass
class CachedTieredCellRunRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredCellRunRuleStore
    entries: dict[str, TieredCellRunRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredCellRunRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredCellRunRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredCellRunRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredCellRunRule]:
        return self.inner.list()


def new_cached_tiered_cell_run_rule_store(
    inner: MemoryTieredCellRunRuleStore,
    ttl: int,
    clock: Clock,
) -> TieredCellRunRuleStore:
    return CachedTieredCellRunRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TieredCellRunRuleQuery:
    """Selects tiered cell run rules. Empty fields match all."""

    owner_team: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredCellRunRule) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredCellRunRule]) -> list[TieredCellRunRule]:
        matched: list[TieredCellRunRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_cell_run_rules(
    store: TieredCellRunRuleStore,
    query: TieredCellRunRuleQuery,
) -> list[TieredCellRunRule]:
    return query.apply(store.list())


class TieredCellRunRuleModifier(Protocol):
    """One step of the tiered cell run rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredCellRunRule, value: float) -> float: ...


@dataclass
class TieredTieredCellRunRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredCellRunRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class OwnerTeamTieredCellRunRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: TieredCellRunRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCellRunRuleRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: TieredCellRunRule, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class RoundingTieredCellRunRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredCellRunRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumTieredCellRunRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredCellRunRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCellRunRuleEngine:
    """Runs the tiered cell run rule steps in order and keeps a trace of each."""

    steps: list[TieredCellRunRuleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredCellRunRule) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredCellRunRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_cell_run_rule_engine() -> TieredCellRunRuleEngine:
    return TieredCellRunRuleEngine(
        steps=[TieredTieredCellRunRuleAdjuster(bounds=[6148.0, 6261.0, 7776.0, 9125.0], rates=[1.17, 1.13, 0.91, 1.04]), OwnerTeamTieredCellRunRuleAdjuster(factors={"south": 0.91, "north": 0.89}), TieredCellRunRuleRevisionOffsetAdjuster(weight=1.06), RoundingTieredCellRunRuleAdjuster(step=5.0), MinimumTieredCellRunRuleAdjuster(minimum=30.7)],
        trace=[],
        floor=4.2,
        ceiling=12886.2,
    )


@dataclass
class TieredCellRunRuleCoordinator:
    """Moves tiered cell run rules through their life cycle and keeps a journal of what it did."""

    store: TieredCellRunRuleStore
    validator: TieredCellRunRuleValidator
    clock: Clock
    journal: list[str]
    engine: TieredCellRunRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered cell run rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredCellRunRuleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered cell run rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredCellRunRuleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered cell run rule {code} not found")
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


def new_tiered_cell_run_rule_coordinator(
    store: TieredCellRunRuleStore,
    clock: Clock,
) -> TieredCellRunRuleCoordinator:
    return TieredCellRunRuleCoordinator(
        store=store,
        validator=default_tiered_cell_run_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_cell_run_rule_engine(),
    )


def tiered_cell_run_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def classify_tiered_cell_run_rule(score: float) -> str:
    """Names the band a tiered cell run rule score falls in."""
    if score < 18.4:
        return "elevated"
    if score < 90.6:
        return "minimal"
    return "ok"


def probe_tiered_cell_run_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-cell-run-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
