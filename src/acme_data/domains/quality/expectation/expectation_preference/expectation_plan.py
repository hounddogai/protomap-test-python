"""Expectation plans: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.set_bundle.fallback_rule_set_audit import fallback_rule_set_audit_weight
from acme_data.domains.quality.rule_set.set_bundle.rolling_rule_set_bundle import RollingRuleSetBundle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class ExpectationPlanStatus(StrEnum):
    """Where a expectation plan is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ExpectationPlan:
    """One expectation plan, with what the planners need to act on it."""

    code: str
    label: str
    margin: float
    ends_at: int
    job_id: str
    attempts: int
    country: str
    bytes_scanned: int
    archived: bool
    watermark: int
    status: ExpectationPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationPlanStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ExpectationPlanStatus) -> bool:
        match self.status:
            case ExpectationPlanStatus.CREATED:
                return next_ == ExpectationPlanStatus.PUBLISHED
            case ExpectationPlanStatus.VALIDATED:
                return next_ == ExpectationPlanStatus.RETIRED
            case ExpectationPlanStatus.PUBLISHED:
                return next_ == ExpectationPlanStatus.RETIRED
        return False

    def move_to(self, next_: ExpectationPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_volume(self) -> float:
        return round(float(self.ends_at) + float(self.watermark), 2)

    def copy(self) -> ExpectationPlan:
        return ExpectationPlan(
            code=self.code,
            label=self.label,
            margin=self.margin,
            ends_at=self.ends_at,
            job_id=self.job_id,
            attempts=self.attempts,
            country=self.country,
            bytes_scanned=self.bytes_scanned,
            archived=self.archived,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_expectation_plan(code: str, label: str) -> ExpectationPlan:
    """Starts a expectation plan in status created."""
    return ExpectationPlan(
        code=code,
        label=label,
        margin=0.0,
        ends_at=0,
        job_id="",
        attempts=0,
        country="",
        bytes_scanned=0,
        archived=False,
        watermark=0,
        status=ExpectationPlanStatus.CREATED,
    )


class ExpectationPlanRule(Protocol):
    """A rule a expectation plan must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationPlan) -> list[str]: ...


@dataclass
class ExpectationPlanMarginRangeRule:
    min: float
    max: float

    def check(self, item: ExpectationPlan) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class ExpectationPlanJobIdLengthRule:
    max_length: int

    def check(self, item: ExpectationPlan) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationPlanCodePrefixRule:
    prefix: str

    def check(self, item: ExpectationPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExpectationPlanArchivedGuardRule:
    limit: float

    def check(self, item: ExpectationPlan) -> list[str]:
        if item.archived and item.margin > self.limit:
            return [f"margin {item.margin} exceeds {self.limit} while archived"]
        return []


@dataclass
class ExpectationPlanValidator:
    """Runs every rule of a expectation plan."""

    rules: list[ExpectationPlanRule]

    def validate(self, item: ExpectationPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExpectationPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_plan_validator() -> ExpectationPlanValidator:
    return ExpectationPlanValidator(
        rules=[ExpectationPlanMarginRangeRule(min=7.8, max=208.3), ExpectationPlanJobIdLengthRule(max_length=1000), ExpectationPlanCodePrefixRule(prefix="ACM"), ExpectationPlanArchivedGuardRule(limit=8.7)],
    )


class ExpectationPlanStore(Protocol):
    """Keeps expectation plans by code."""

    def find(self, code: str) -> ExpectationPlan | None: ...

    def save(self, item: ExpectationPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationPlan]: ...


@dataclass
class MemoryExpectationPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationPlan]
    order: list[str]

    def find(self, code: str) -> ExpectationPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationPlan) -> None:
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

    def list(self) -> list[ExpectationPlan]:
        out: list[ExpectationPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_plan_store() -> ExpectationPlanStore:
    return MemoryExpectationPlanStore(items={}, order=[])


@dataclass
class CachedExpectationPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationPlanStore
    entries: dict[str, ExpectationPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationPlan]:
        return self.inner.list()


def new_cached_expectation_plan_store(
    inner: MemoryExpectationPlanStore,
    ttl: int,
    clock: Clock,
) -> ExpectationPlanStore:
    return CachedExpectationPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExpectationPlanQuery:
    """Selects expectation plans. Empty fields match all."""

    country: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationPlan) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationPlan]) -> list[ExpectationPlan]:
        matched: list[ExpectationPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_plans(store: ExpectationPlanStore, query: ExpectationPlanQuery) -> list[ExpectationPlan]:
    return query.apply(store.list())


class ExpectationPlanFactor(Protocol):
    """One step of the expectation plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationPlan, value: float) -> float: ...


@dataclass
class CapExpectationPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExpectationPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentExpectationPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExpectationPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExpectationPlanWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: ExpectationPlan, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class FlaggedExpectationPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumExpectationPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExpectationPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CountryExpectationPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ExpectationPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ExpectationPlanEngine:
    """Runs the expectation plan steps in order and keeps a trace of each."""

    steps: list[ExpectationPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExpectationPlan) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExpectationPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_expectation_plan_engine(flags: Registry) -> ExpectationPlanEngine:
    return ExpectationPlanEngine(
        steps=[CapExpectationPlanAdjuster(cap=38729.0), PercentExpectationPlanAdjuster(percent=2.0), ExpectationPlanWatermarkOffsetAdjuster(weight=1.8), FlaggedExpectationPlanAdjuster(flags=flags, flag="expectation-plan-weighted", percent=7.4), MinimumExpectationPlanAdjuster(minimum=26.5), CountryExpectationPlanAdjuster(factors={"south": 1.36, "online": 1.3})],
        trace=[],
        floor=0.8,
        ceiling=10789.2,
    )


@dataclass
class ExpectationPlanView:
    """How screens and exports show a expectation plan."""

    code: str
    label: str
    margin_text: str
    ends_at: str
    job_id_text: str
    attempts: str
    country: str
    bytes_scanned_text: str
    archived: str
    watermark_text: str
    status_label: str


def to_expectation_plan_view(item: ExpectationPlan) -> ExpectationPlanView:
    return ExpectationPlanView(
        code=item.code,
        label=item.label,
        margin_text=format(item.margin, ".2f"),
        ends_at=str(item.ends_at),
        job_id_text=item.job_id,
        attempts=str(item.attempts),
        country=truncate(item.country, 64),
        bytes_scanned_text=str(item.bytes_scanned),
        archived=f"{item.archived}",
        watermark_text=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_expectation_plan_views(items: list[ExpectationPlan]) -> list[ExpectationPlanView]:
    views: list[ExpectationPlanView] = []
    for item in items:
        views.append(to_expectation_plan_view(item))
    return views


def sum_expectation_plan_view(view: ExpectationPlanView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_ends_at = int(view.ends_at)
    parsed_attempts = int(view.attempts)
    return parsed_margin + float(parsed_ends_at) + float(parsed_attempts)


@dataclass
class ExpectationPlanWorkflow:
    """Moves expectation plans through their life cycle and keeps a journal of what it did."""

    store: ExpectationPlanStore
    validator: ExpectationPlanValidator
    clock: Clock
    journal: list[str]
    engine: ExpectationPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExpectationPlanStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExpectationPlanStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation plan {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_expectation_plan_workflow(
    store: ExpectationPlanStore,
    clock: Clock,
    flags: Registry,
) -> ExpectationPlanWorkflow:
    return ExpectationPlanWorkflow(
        store=store,
        validator=default_expectation_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_expectation_plan_engine(flags),
    )


def expectation_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36926.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36926.0:
            break
        spent += amount
        accepted += 1
    return accepted


def expectation_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rolling_rule_set_bundles_for_plan(items: list[RollingRuleSetBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_expectation_plans_from_bundle(items: list[RollingRuleSetBundle]) -> list[ExpectationPlan]:
    out: list[ExpectationPlan] = []
    for item in items:
        derived = new_expectation_plan(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_expectation_plan(item: ExpectationPlan) -> float:
    return fallback_rule_set_audit_weight(4, True)
