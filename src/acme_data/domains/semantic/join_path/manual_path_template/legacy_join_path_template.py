"""Legacy join path templates: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.plan_rule.regional_query_plan_claim import RegionalQueryPlanClaim
from acme_data.domains.semantic.query_plan.plan_rule.scheduled_query_plan_template import (
    scheduled_query_plan_template_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class LegacyJoinPathTemplateStatus(StrEnum):
    """Where a legacy join path template is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyJoinPathTemplate:
    """A legacy join path template. Its code is unique within a tenant."""

    code: str
    name: str
    capacity: int
    partition: str
    budget: float
    status: LegacyJoinPathTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyJoinPathTemplateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyJoinPathTemplateStatus) -> bool:
        match self.status:
            case LegacyJoinPathTemplateStatus.NEW:
                match next_:
                    case LegacyJoinPathTemplateStatus.RUNNING | LegacyJoinPathTemplateStatus.FAILED:
                        return True
                return False
            case LegacyJoinPathTemplateStatus.QUEUED:
                match next_:
                    case LegacyJoinPathTemplateStatus.RUNNING | LegacyJoinPathTemplateStatus.FAILED:
                        return True
                return False
            case LegacyJoinPathTemplateStatus.RUNNING:
                return next_ == LegacyJoinPathTemplateStatus.FAILED
            case LegacyJoinPathTemplateStatus.DONE:
                return next_ == LegacyJoinPathTemplateStatus.FAILED
        return False

    def move_to(self, next_: LegacyJoinPathTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy join path template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_volume(self) -> float:
        return round(self.budget - float(self.capacity), 2)

    def copy(self) -> LegacyJoinPathTemplate:
        return LegacyJoinPathTemplate(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            partition=self.partition,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_join_path_template(code: str, name: str) -> LegacyJoinPathTemplate:
    """Starts a legacy join path template in status new."""
    return LegacyJoinPathTemplate(
        code=code,
        name=name,
        capacity=0,
        partition="",
        budget=0.0,
        status=LegacyJoinPathTemplateStatus.NEW,
    )


class LegacyJoinPathTemplateRule(Protocol):
    """A rule a legacy join path template must pass. Check returns its problems, or none."""

    def check(self, item: LegacyJoinPathTemplate) -> list[str]: ...


@dataclass
class LegacyJoinPathTemplateRequiredCodeRule:
    message: str

    def check(self, item: LegacyJoinPathTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyJoinPathTemplateCodeLengthRule:
    max_length: int

    def check(self, item: LegacyJoinPathTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyJoinPathTemplateCodePrefixRule:
    prefix: str

    def check(self, item: LegacyJoinPathTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyJoinPathTemplateValidator:
    """Runs every rule of a legacy join path template."""

    rules: list[LegacyJoinPathTemplateRule]

    def validate(self, item: LegacyJoinPathTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyJoinPathTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyJoinPathTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_join_path_template_validator() -> LegacyJoinPathTemplateValidator:
    return LegacyJoinPathTemplateValidator(
        rules=[LegacyJoinPathTemplateRequiredCodeRule(message="legacy join path template needs a value"), LegacyJoinPathTemplateCodeLengthRule(max_length=3600), LegacyJoinPathTemplateCodePrefixRule(prefix="REF")],
    )


class LegacyJoinPathTemplateStore(Protocol):
    """Keeps legacy join path templates by code."""

    def find(self, code: str) -> LegacyJoinPathTemplate | None: ...

    def save(self, item: LegacyJoinPathTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyJoinPathTemplate]: ...


@dataclass
class MemoryLegacyJoinPathTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyJoinPathTemplate]
    order: list[str]

    def find(self, code: str) -> LegacyJoinPathTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyJoinPathTemplate) -> None:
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

    def list(self) -> list[LegacyJoinPathTemplate]:
        out: list[LegacyJoinPathTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_join_path_template_store() -> LegacyJoinPathTemplateStore:
    return MemoryLegacyJoinPathTemplateStore(items={}, order=[])


@dataclass
class CachedLegacyJoinPathTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyJoinPathTemplateStore
    entries: dict[str, LegacyJoinPathTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyJoinPathTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyJoinPathTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyJoinPathTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyJoinPathTemplate]:
        return self.inner.list()


def new_cached_legacy_join_path_template_store(
    inner: MemoryLegacyJoinPathTemplateStore,
    ttl: int,
    clock: Clock,
) -> LegacyJoinPathTemplateStore:
    return CachedLegacyJoinPathTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyJoinPathTemplateQuery:
    """Selects legacy join path templates. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyJoinPathTemplate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyJoinPathTemplate]) -> list[LegacyJoinPathTemplate]:
        matched: list[LegacyJoinPathTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_join_path_templates(
    store: LegacyJoinPathTemplateStore,
    query: LegacyJoinPathTemplateQuery,
) -> list[LegacyJoinPathTemplate]:
    return query.apply(store.list())


class LegacyJoinPathTemplateFactor(Protocol):
    """One step of the legacy join path template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyJoinPathTemplate, value: float) -> float: ...


@dataclass
class CapLegacyJoinPathTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyJoinPathTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyJoinPathTemplateBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: LegacyJoinPathTemplate, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class NameLegacyJoinPathTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LegacyJoinPathTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentLegacyJoinPathTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyJoinPathTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLegacyJoinPathTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyJoinPathTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLegacyJoinPathTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyJoinPathTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyJoinPathTemplateEngine:
    """Runs the legacy join path template steps in order and keeps a trace of each."""

    steps: list[LegacyJoinPathTemplateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyJoinPathTemplate) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyJoinPathTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_join_path_template_engine() -> LegacyJoinPathTemplateEngine:
    return LegacyJoinPathTemplateEngine(
        steps=[CapLegacyJoinPathTemplateAdjuster(cap=25685.0), LegacyJoinPathTemplateBudgetOffsetAdjuster(weight=0.52), NameLegacyJoinPathTemplateAdjuster(factors={"east": 1.04, "south": 0.89}), PercentLegacyJoinPathTemplateAdjuster(percent=-15.3), RoundingLegacyJoinPathTemplateAdjuster(step=0.5), TieredLegacyJoinPathTemplateAdjuster(bounds=[440.0, 3578.0], rates=[1.13, 0.87])],
        trace=[],
        floor=1.5,
        ceiling=91267.4,
    )


def legacy_join_path_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28491.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28491.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_legacy_join_path_template(score: float) -> str:
    """Names the band a legacy join path template score falls in."""
    if score < 4.0:
        return "critical"
    if score < 25.4:
        return "medium"
    if score < 51.1:
        return "elevated"
    return "ok"


def merge_legacy_join_path_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_join_path_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_regional_query_plan_claims_for_template(items: list[RegionalQueryPlanClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_legacy_join_path_templates_from_claim(
    items: list[RegionalQueryPlanClaim],
) -> list[LegacyJoinPathTemplate]:
    out: list[LegacyJoinPathTemplate] = []
    for item in items:
        derived = new_legacy_join_path_template(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def split_legacy_join_path_template(item: LegacyJoinPathTemplate) -> str:
    return scheduled_query_plan_template_bucket(item.net_volume())
