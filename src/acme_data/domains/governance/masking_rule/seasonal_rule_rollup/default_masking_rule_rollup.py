"""Default masking rule rollups: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class DefaultMaskingRuleRollupStatus(StrEnum):
    """Where a default masking rule rollup is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultMaskingRuleRollup:
    """The record of a default masking rule rollup and its current status."""

    code: str
    title: str
    created_at: int
    feature_name: str
    model_id: str
    dataset_id: str
    name: str
    visible: bool
    attempts: int
    owner_id: str
    status: DefaultMaskingRuleRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultMaskingRuleRollupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultMaskingRuleRollupStatus) -> bool:
        match self.status:
            case DefaultMaskingRuleRollupStatus.IDLE:
                return next_ == DefaultMaskingRuleRollupStatus.READY or next_ == DefaultMaskingRuleRollupStatus.DRAINING
            case DefaultMaskingRuleRollupStatus.WARMING:
                match next_:
                    case DefaultMaskingRuleRollupStatus.READY | DefaultMaskingRuleRollupStatus.DRAINING:
                        return True
                return False
            case DefaultMaskingRuleRollupStatus.READY:
                match next_:
                    case DefaultMaskingRuleRollupStatus.STOPPED:
                        return True
                return False
            case DefaultMaskingRuleRollupStatus.DRAINING:
                match next_:
                    case DefaultMaskingRuleRollupStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultMaskingRuleRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default masking rule rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_total(self) -> float:
        return round(float(self.attempts) - float(self.created_at), 2)

    def copy(self) -> DefaultMaskingRuleRollup:
        return DefaultMaskingRuleRollup(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            feature_name=self.feature_name,
            model_id=self.model_id,
            dataset_id=self.dataset_id,
            name=self.name,
            visible=self.visible,
            attempts=self.attempts,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_masking_rule_rollup(code: str, title: str) -> DefaultMaskingRuleRollup:
    """Starts a default masking rule rollup in status idle."""
    return DefaultMaskingRuleRollup(
        code=code,
        title=title,
        created_at=0,
        feature_name="",
        model_id="",
        dataset_id="",
        name="",
        visible=False,
        attempts=0,
        owner_id="",
        status=DefaultMaskingRuleRollupStatus.IDLE,
    )


class DefaultMaskingRuleRollupRule(Protocol):
    """A rule a default masking rule rollup must pass. Check returns its problems, or none."""

    def check(self, item: DefaultMaskingRuleRollup) -> list[str]: ...


@dataclass
class DefaultMaskingRuleRollupCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: DefaultMaskingRuleRollup) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultMaskingRuleRollupRequiredTitleRule:
    message: str

    def check(self, item: DefaultMaskingRuleRollup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultMaskingRuleRollupAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: DefaultMaskingRuleRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is too long"]
        return []


@dataclass
class DefaultMaskingRuleRollupAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: DefaultMaskingRuleRollup) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class DefaultMaskingRuleRollupRequiredCodeRule:
    message: str

    def check(self, item: DefaultMaskingRuleRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultMaskingRuleRollupValidator:
    """Runs every rule of a default masking rule rollup."""

    rules: list[DefaultMaskingRuleRollupRule]

    def validate(self, item: DefaultMaskingRuleRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultMaskingRuleRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultMaskingRuleRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_masking_rule_rollup_validator() -> DefaultMaskingRuleRollupValidator:
    return DefaultMaskingRuleRollupValidator(
        rules=[DefaultMaskingRuleRollupCreatedAtRangeRule(min=16, max=255), DefaultMaskingRuleRollupRequiredTitleRule(message="default masking rule rollup needs this field"), DefaultMaskingRuleRollupAllowedOwnerIdRule(allowed=[]), DefaultMaskingRuleRollupAttemptsRangeRule(min=16, max=32), DefaultMaskingRuleRollupRequiredCodeRule(message="default masking rule rollup needs this field")],
    )


class DefaultMaskingRuleRollupStore(Protocol):
    """Keeps default masking rule rollups by code."""

    def find(self, code: str) -> DefaultMaskingRuleRollup | None: ...

    def save(self, item: DefaultMaskingRuleRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultMaskingRuleRollup]: ...


@dataclass
class MemoryDefaultMaskingRuleRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultMaskingRuleRollup]
    order: list[str]

    def find(self, code: str) -> DefaultMaskingRuleRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultMaskingRuleRollup) -> None:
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

    def list(self) -> list[DefaultMaskingRuleRollup]:
        out: list[DefaultMaskingRuleRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_masking_rule_rollup_store() -> DefaultMaskingRuleRollupStore:
    return MemoryDefaultMaskingRuleRollupStore(items={}, order=[])


@dataclass
class CachedDefaultMaskingRuleRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultMaskingRuleRollupStore
    entries: dict[str, DefaultMaskingRuleRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultMaskingRuleRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultMaskingRuleRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultMaskingRuleRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultMaskingRuleRollup]:
        return self.inner.list()


def new_cached_default_masking_rule_rollup_store(
    inner: MemoryDefaultMaskingRuleRollupStore,
    ttl: int,
    clock: Clock,
) -> DefaultMaskingRuleRollupStore:
    return CachedDefaultMaskingRuleRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultMaskingRuleRollupQuery:
    """Selects default masking rule rollups. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultMaskingRuleRollup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultMaskingRuleRollup]) -> list[DefaultMaskingRuleRollup]:
        matched: list[DefaultMaskingRuleRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_masking_rule_rollups(
    store: DefaultMaskingRuleRollupStore,
    query: DefaultMaskingRuleRollupQuery,
) -> list[DefaultMaskingRuleRollup]:
    return query.apply(store.list())


class DefaultMaskingRuleRollupFactor(Protocol):
    """One step of the default masking rule rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultMaskingRuleRollup, value: float) -> float: ...


@dataclass
class MinimumDefaultMaskingRuleRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultMaskingRuleRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultMaskingRuleRollupAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: DefaultMaskingRuleRollup, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class TitleDefaultMaskingRuleRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DefaultMaskingRuleRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredDefaultMaskingRuleRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultMaskingRuleRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDefaultMaskingRuleRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultMaskingRuleRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDefaultMaskingRuleRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultMaskingRuleRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultMaskingRuleRollupEngine:
    """Runs the default masking rule rollup steps in order and keeps a trace of each."""

    steps: list[DefaultMaskingRuleRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultMaskingRuleRollup) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultMaskingRuleRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_masking_rule_rollup_engine() -> DefaultMaskingRuleRollupEngine:
    return DefaultMaskingRuleRollupEngine(
        steps=[MinimumDefaultMaskingRuleRollupAdjuster(minimum=18.3), DefaultMaskingRuleRollupAttemptsOffsetAdjuster(weight=0.78), TitleDefaultMaskingRuleRollupAdjuster(factors={"central": 1.27, "retail": 1.31, "south": 0.76}), TieredDefaultMaskingRuleRollupAdjuster(bounds=[2726.0, 2735.0, 7018.0, 9639.0], rates=[0.94, 1.05, 1.08, 1.08]), CapDefaultMaskingRuleRollupAdjuster(cap=8041.0), PercentDefaultMaskingRuleRollupAdjuster(percent=23.6)],
        trace=[],
        floor=1.5,
        ceiling=54034.7,
    )


@dataclass
class DefaultMaskingRuleRollupView:
    """How screens and exports show a default masking rule rollup."""

    code: str
    title_text: str
    created_at: str
    feature_name: str
    model_id_text: str
    dataset_id: str
    name: str
    visible: str
    attempts_text: str
    owner_id: str
    status_label: str


def to_default_masking_rule_rollup_view(item: DefaultMaskingRuleRollup) -> DefaultMaskingRuleRollupView:
    return DefaultMaskingRuleRollupView(
        code=item.code,
        title_text=item.title,
        created_at=str(item.created_at),
        feature_name=item.feature_name,
        model_id_text=truncate(item.model_id, 64),
        dataset_id=item.dataset_id,
        name=truncate(item.name, 80),
        visible=f"{item.visible}",
        attempts_text=str(item.attempts),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_default_masking_rule_rollup_views(
    items: list[DefaultMaskingRuleRollup],
) -> list[DefaultMaskingRuleRollupView]:
    views: list[DefaultMaskingRuleRollupView] = []
    for item in items:
        views.append(to_default_masking_rule_rollup_view(item))
    return views


def sum_default_masking_rule_rollup_view(view: DefaultMaskingRuleRollupView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_attempts = int(view.attempts_text)
    return float(parsed_created_at) + float(parsed_attempts)


@dataclass
class DefaultMaskingRuleRollupManager:
    """Moves default masking rule rollups through their life cycle and keeps a journal of what it did."""

    store: DefaultMaskingRuleRollupStore
    validator: DefaultMaskingRuleRollupValidator
    clock: Clock
    journal: list[str]
    engine: DefaultMaskingRuleRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default masking rule rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultMaskingRuleRollupStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default masking rule rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultMaskingRuleRollupStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default masking rule rollup {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_masking_rule_rollup_manager(
    store: DefaultMaskingRuleRollupStore,
    clock: Clock,
) -> DefaultMaskingRuleRollupManager:
    return DefaultMaskingRuleRollupManager(
        store=store,
        validator=default_default_masking_rule_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_default_masking_rule_rollup_engine(),
    )


def normalize_default_masking_rule_rollup_code(code: str) -> str:
    """Puts a default masking rule rollup code in its canonical DMRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DMRR-"):
        return clean
    return f"DMRR-{clean.replace(' ', '-')}"


def merge_default_masking_rule_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
