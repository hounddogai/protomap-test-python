"""Capped rule set baselines: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class CappedRuleSetBaselineStatus(StrEnum):
    """Where a capped rule set baseline is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedRuleSetBaseline:
    """One capped rule set baseline, with what the planners need to act on it."""

    code: str
    name: str
    sample_rate: float
    description: str
    visible: bool
    updated_at: int
    starts_at: int
    status: CappedRuleSetBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedRuleSetBaselineStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedRuleSetBaselineStatus) -> bool:
        match self.status:
            case CappedRuleSetBaselineStatus.PROPOSED:
                match next_:
                    case CappedRuleSetBaselineStatus.APPROVED | CappedRuleSetBaselineStatus.REJECTED:
                        return True
                return False
            case CappedRuleSetBaselineStatus.APPROVED:
                match next_:
                    case CappedRuleSetBaselineStatus.REJECTED:
                        return True
                return False
            case CappedRuleSetBaselineStatus.REJECTED:
                match next_:
                    case CappedRuleSetBaselineStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CappedRuleSetBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped rule set baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_exposure(self) -> float:
        return round(float(self.updated_at) * float(self.starts_at), 2)

    def copy(self) -> CappedRuleSetBaseline:
        return CappedRuleSetBaseline(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            description=self.description,
            visible=self.visible,
            updated_at=self.updated_at,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_rule_set_baseline(code: str, name: str) -> CappedRuleSetBaseline:
    """Starts a capped rule set baseline in status proposed."""
    return CappedRuleSetBaseline(
        code=code,
        name=name,
        sample_rate=0.0,
        description="",
        visible=False,
        updated_at=0,
        starts_at=0,
        status=CappedRuleSetBaselineStatus.PROPOSED,
    )


class CappedRuleSetBaselineRule(Protocol):
    """A rule a capped rule set baseline must pass. Check returns its problems, or none."""

    def check(self, item: CappedRuleSetBaseline) -> list[str]: ...


@dataclass
class CappedRuleSetBaselineNameLengthRule:
    max_length: int

    def check(self, item: CappedRuleSetBaseline) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedRuleSetBaselineCodePrefixRule:
    prefix: str

    def check(self, item: CappedRuleSetBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedRuleSetBaselineAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: CappedRuleSetBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is below minimum"]
        return []


@dataclass
class CappedRuleSetBaselineValidator:
    """Runs every rule of a capped rule set baseline."""

    rules: list[CappedRuleSetBaselineRule]

    def validate(self, item: CappedRuleSetBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedRuleSetBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedRuleSetBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_rule_set_baseline_validator() -> CappedRuleSetBaselineValidator:
    return CappedRuleSetBaselineValidator(
        rules=[CappedRuleSetBaselineNameLengthRule(max_length=3600), CappedRuleSetBaselineCodePrefixRule(prefix="Q"), CappedRuleSetBaselineAllowedDescriptionRule(allowed=["regional"])],
    )


class CappedRuleSetBaselineStore(Protocol):
    """Keeps capped rule set baselines by code."""

    def find(self, code: str) -> CappedRuleSetBaseline | None: ...

    def save(self, item: CappedRuleSetBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedRuleSetBaseline]: ...


@dataclass
class MemoryCappedRuleSetBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedRuleSetBaseline]
    order: list[str]

    def find(self, code: str) -> CappedRuleSetBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedRuleSetBaseline) -> None:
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

    def list(self) -> list[CappedRuleSetBaseline]:
        out: list[CappedRuleSetBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_rule_set_baseline_store() -> CappedRuleSetBaselineStore:
    return MemoryCappedRuleSetBaselineStore(items={}, order=[])


@dataclass
class CachedCappedRuleSetBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedRuleSetBaselineStore
    entries: dict[str, CappedRuleSetBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedRuleSetBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedRuleSetBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedRuleSetBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedRuleSetBaseline]:
        return self.inner.list()


def new_cached_capped_rule_set_baseline_store(
    inner: MemoryCappedRuleSetBaselineStore,
    ttl: int,
    clock: Clock,
) -> CappedRuleSetBaselineStore:
    return CachedCappedRuleSetBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedRuleSetBaselineQuery:
    """Selects capped rule set baselines. Empty fields match all."""

    name: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedRuleSetBaseline) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedRuleSetBaseline]) -> list[CappedRuleSetBaseline]:
        matched: list[CappedRuleSetBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_rule_set_baselines(
    store: CappedRuleSetBaselineStore,
    query: CappedRuleSetBaselineQuery,
) -> list[CappedRuleSetBaseline]:
    return query.apply(store.list())


class CappedRuleSetBaselineAdjuster(Protocol):
    """One step of the capped rule set baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedRuleSetBaseline, value: float) -> float: ...


@dataclass
class MinimumCappedRuleSetBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedRuleSetBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapCappedRuleSetBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedRuleSetBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedCappedRuleSetBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedRuleSetBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedRuleSetBaselineUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: CappedRuleSetBaseline, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class CappedRuleSetBaselineEngine:
    """Runs the capped rule set baseline steps in order and keeps a trace of each."""

    steps: list[CappedRuleSetBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedRuleSetBaseline) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedRuleSetBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_rule_set_baseline_engine(flags: Registry) -> CappedRuleSetBaselineEngine:
    return CappedRuleSetBaselineEngine(
        steps=[MinimumCappedRuleSetBaselineAdjuster(minimum=25.0), CapCappedRuleSetBaselineAdjuster(cap=44974.0), FlaggedCappedRuleSetBaselineAdjuster(flags=flags, flag="capped-rule-set-baseline-seasonal", percent=-5.4), CappedRuleSetBaselineUpdatedAtOffsetAdjuster(weight=0.36)],
        trace=[],
        floor=1.8,
        ceiling=95810.9,
    )


@dataclass
class CappedRuleSetBaselineView:
    """How screens and exports show a capped rule set baseline."""

    code: str
    name: str
    sample_rate: str
    description_text: str
    visible: str
    updated_at: str
    starts_at_text: str
    status_label: str


def to_capped_rule_set_baseline_view(item: CappedRuleSetBaseline) -> CappedRuleSetBaselineView:
    return CappedRuleSetBaselineView(
        code=truncate(item.code, 64),
        name=truncate(item.name, 80),
        sample_rate=format(item.sample_rate, ".2f"),
        description_text=truncate(item.description, 80),
        visible=f"{item.visible}",
        updated_at=str(item.updated_at),
        starts_at_text=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_capped_rule_set_baseline_views(items: list[CappedRuleSetBaseline]) -> list[CappedRuleSetBaselineView]:
    views: list[CappedRuleSetBaselineView] = []
    for item in items:
        views.append(to_capped_rule_set_baseline_view(item))
    return views


def sum_capped_rule_set_baseline_view(view: CappedRuleSetBaselineView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_updated_at = int(view.updated_at)
    parsed_starts_at = int(view.starts_at_text)
    return parsed_sample_rate + float(parsed_updated_at) + float(parsed_starts_at)


@dataclass
class CappedRuleSetBaselineWorkflow:
    """Moves capped rule set baselines through their life cycle and keeps a journal of what it did."""

    store: CappedRuleSetBaselineStore
    validator: CappedRuleSetBaselineValidator
    clock: Clock
    journal: list[str]
    engine: CappedRuleSetBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped rule set baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedRuleSetBaselineStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped rule set baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedRuleSetBaselineStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped rule set baseline {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_rule_set_baseline_workflow(
    store: CappedRuleSetBaselineStore,
    clock: Clock,
    flags: Registry,
) -> CappedRuleSetBaselineWorkflow:
    return CappedRuleSetBaselineWorkflow(
        store=store,
        validator=default_capped_rule_set_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_rule_set_baseline_engine(flags),
    )


def merge_capped_rule_set_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_capped_rule_set_baseline(score: float) -> str:
    """Names the band a capped rule set baseline score falls in."""
    if score < 3.8:
        return "medium"
    if score < 7.4:
        return "minimal"
    if score < 76.4:
        return "critical"
    return "watch"


def capped_rule_set_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
