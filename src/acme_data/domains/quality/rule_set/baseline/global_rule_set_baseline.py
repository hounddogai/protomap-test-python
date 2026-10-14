"""Global rule set baselines: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlobalRuleSetBaselineStatus(StrEnum):
    """Where a global rule set baseline is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalRuleSetBaseline:
    """The record of a global rule set baseline and its current status."""

    code: str
    label: str
    window_days: int
    visible: bool
    retries: int
    quantity: int
    freshness_hours: int
    attempts: int
    owner_id: str
    status: GlobalRuleSetBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalRuleSetBaselineStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalRuleSetBaselineStatus) -> bool:
        match self.status:
            case GlobalRuleSetBaselineStatus.OPEN:
                match next_:
                    case GlobalRuleSetBaselineStatus.ARCHIVED:
                        return True
                return False
            case GlobalRuleSetBaselineStatus.IN_REVIEW:
                match next_:
                    case GlobalRuleSetBaselineStatus.REOPENED:
                        return True
                return False
            case GlobalRuleSetBaselineStatus.RESOLVED:
                return next_ == GlobalRuleSetBaselineStatus.REOPENED or next_ == GlobalRuleSetBaselineStatus.ARCHIVED
            case GlobalRuleSetBaselineStatus.REOPENED:
                match next_:
                    case GlobalRuleSetBaselineStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalRuleSetBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global rule set baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'global rule set baseline'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.window_days) * float(self.retries), 2)

    def copy(self) -> GlobalRuleSetBaseline:
        return GlobalRuleSetBaseline(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            visible=self.visible,
            retries=self.retries,
            quantity=self.quantity,
            freshness_hours=self.freshness_hours,
            attempts=self.attempts,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_rule_set_baseline(code: str, label: str) -> GlobalRuleSetBaseline:
    """Starts a global rule set baseline in status open."""
    return GlobalRuleSetBaseline(
        code=code,
        label=label,
        window_days=0,
        visible=False,
        retries=0,
        quantity=0,
        freshness_hours=0,
        attempts=0,
        owner_id="",
        status=GlobalRuleSetBaselineStatus.OPEN,
    )


class GlobalRuleSetBaselineRule(Protocol):
    """A rule a global rule set baseline must pass. Check returns its problems, or none."""

    def check(self, item: GlobalRuleSetBaseline) -> list[str]: ...


@dataclass
class GlobalRuleSetBaselineVisibleGuardRule:
    limit: int

    def check(self, item: GlobalRuleSetBaseline) -> list[str]:
        if item.visible and item.window_days > self.limit:
            return [f"window days {item.window_days} exceeds {self.limit} while visible"]
        return []


@dataclass
class GlobalRuleSetBaselineWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: GlobalRuleSetBaseline) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class GlobalRuleSetBaselineRequiredCodeRule:
    message: str

    def check(self, item: GlobalRuleSetBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalRuleSetBaselineFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: GlobalRuleSetBaseline) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class GlobalRuleSetBaselineCodePrefixRule:
    prefix: str

    def check(self, item: GlobalRuleSetBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalRuleSetBaselineCodeLengthRule:
    max_length: int

    def check(self, item: GlobalRuleSetBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRuleSetBaselineValidator:
    """Runs every rule of a global rule set baseline."""

    rules: list[GlobalRuleSetBaselineRule]

    def validate(self, item: GlobalRuleSetBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalRuleSetBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalRuleSetBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_rule_set_baseline_validator() -> GlobalRuleSetBaselineValidator:
    return GlobalRuleSetBaselineValidator(
        rules=[GlobalRuleSetBaselineVisibleGuardRule(limit=255), GlobalRuleSetBaselineWindowDaysRangeRule(min=32, max=3600), GlobalRuleSetBaselineRequiredCodeRule(message="global rule set baseline needs an entry"), GlobalRuleSetBaselineFreshnessHoursRangeRule(min=16, max=80), GlobalRuleSetBaselineCodePrefixRule(prefix="ACM"), GlobalRuleSetBaselineCodeLengthRule(max_length=16)],
    )


class GlobalRuleSetBaselineStore(Protocol):
    """Keeps global rule set baselines by code."""

    def find(self, code: str) -> GlobalRuleSetBaseline | None: ...

    def save(self, item: GlobalRuleSetBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalRuleSetBaseline]: ...


@dataclass
class MemoryGlobalRuleSetBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalRuleSetBaseline]
    order: list[str]

    def find(self, code: str) -> GlobalRuleSetBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalRuleSetBaseline) -> None:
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

    def list(self) -> list[GlobalRuleSetBaseline]:
        out: list[GlobalRuleSetBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_rule_set_baseline_store() -> GlobalRuleSetBaselineStore:
    return MemoryGlobalRuleSetBaselineStore(items={}, order=[])


@dataclass
class CachedGlobalRuleSetBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalRuleSetBaselineStore
    entries: dict[str, GlobalRuleSetBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalRuleSetBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalRuleSetBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalRuleSetBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalRuleSetBaseline]:
        return self.inner.list()


def new_cached_global_rule_set_baseline_store(
    inner: MemoryGlobalRuleSetBaselineStore,
    ttl: int,
    clock: Clock,
) -> GlobalRuleSetBaselineStore:
    return CachedGlobalRuleSetBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalRuleSetBaselineQuery:
    """Selects global rule set baselines. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalRuleSetBaseline) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalRuleSetBaseline]) -> list[GlobalRuleSetBaseline]:
        matched: list[GlobalRuleSetBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_rule_set_baselines(
    store: GlobalRuleSetBaselineStore,
    query: GlobalRuleSetBaselineQuery,
) -> list[GlobalRuleSetBaseline]:
    return query.apply(store.list())


class GlobalRuleSetBaselineModifier(Protocol):
    """One step of the global rule set baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalRuleSetBaseline, value: float) -> float: ...


@dataclass
class CapGlobalRuleSetBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalRuleSetBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlobalRuleSetBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalRuleSetBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlobalRuleSetBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalRuleSetBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelGlobalRuleSetBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: GlobalRuleSetBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentGlobalRuleSetBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalRuleSetBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalRuleSetBaselineEngine:
    """Runs the global rule set baseline steps in order and keeps a trace of each."""

    steps: list[GlobalRuleSetBaselineModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalRuleSetBaseline) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalRuleSetBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_rule_set_baseline_engine(flags: Registry) -> GlobalRuleSetBaselineEngine:
    return GlobalRuleSetBaselineEngine(
        steps=[CapGlobalRuleSetBaselineAdjuster(cap=27392.0), FlaggedGlobalRuleSetBaselineAdjuster(flags=flags, flag="global-rule-set-baseline-tiered", percent=8.6), TieredGlobalRuleSetBaselineAdjuster(bounds=[1314.0, 7040.0, 7232.0, 9344.0], rates=[1.03, 1.18, 1.11, 0.95]), LabelGlobalRuleSetBaselineAdjuster(factors={"online": 1.39, "south": 1.26}), PercentGlobalRuleSetBaselineAdjuster(percent=21.3)],
        trace=[],
        floor=4.7,
        ceiling=41944.3,
    )


@dataclass
class GlobalRuleSetBaselineCoordinator:
    """Moves global rule set baselines through their life cycle and keeps a journal of what it did."""

    store: GlobalRuleSetBaselineStore
    validator: GlobalRuleSetBaselineValidator
    clock: Clock
    journal: list[str]
    engine: GlobalRuleSetBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global rule set baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalRuleSetBaselineStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global rule set baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalRuleSetBaselineStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global rule set baseline {code} not found")
        result = self.engine.compute(item)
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


def new_global_rule_set_baseline_coordinator(
    store: GlobalRuleSetBaselineStore,
    clock: Clock,
    flags: Registry,
) -> GlobalRuleSetBaselineCoordinator:
    return GlobalRuleSetBaselineCoordinator(
        store=store,
        validator=default_global_rule_set_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_global_rule_set_baseline_engine(flags),
    )


def global_rule_set_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 270.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 270.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_global_rule_set_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-rule-set-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def global_rule_set_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def normalize_global_rule_set_baseline_code(code: str) -> str:
    """Puts a global rule set baseline code in its canonical GRSB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GRSB-"):
        return clean
    return f"GRSB-{clean.replace(' ', '-')}"
