"""Capped check run plans: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedCheckRunPlanStatus(StrEnum):
    """Where a capped check run plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedCheckRunPlan:
    """A capped check run plan. Its code is unique within a tenant."""

    code: str
    name: str
    weight: float
    null_ratio: float
    created_at: int
    locale: str
    batch_size: int
    partition: str
    window_days: int
    attributes: dict[str, str]
    status: CappedCheckRunPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCheckRunPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedCheckRunPlanStatus) -> bool:
        match self.status:
            case CappedCheckRunPlanStatus.PROPOSED:
                return next_ == CappedCheckRunPlanStatus.APPROVED
            case CappedCheckRunPlanStatus.APPROVED:
                return next_ == CappedCheckRunPlanStatus.REJECTED or next_ == CappedCheckRunPlanStatus.WITHDRAWN
            case CappedCheckRunPlanStatus.REJECTED:
                return next_ == CappedCheckRunPlanStatus.WITHDRAWN
        return False

    def move_to(self, next_: CappedCheckRunPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped check run plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'capped check run plan'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(self.null_ratio * float(self.batch_size), 2)

    def copy(self) -> CappedCheckRunPlan:
        return CappedCheckRunPlan(
            code=self.code,
            name=self.name,
            weight=self.weight,
            null_ratio=self.null_ratio,
            created_at=self.created_at,
            locale=self.locale,
            batch_size=self.batch_size,
            partition=self.partition,
            window_days=self.window_days,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_capped_check_run_plan(code: str, name: str) -> CappedCheckRunPlan:
    """Starts a capped check run plan in status proposed."""
    return CappedCheckRunPlan(
        code=code,
        name=name,
        weight=0.0,
        null_ratio=0.0,
        created_at=0,
        locale="",
        batch_size=0,
        partition="",
        window_days=0,
        attributes={},
        status=CappedCheckRunPlanStatus.PROPOSED,
    )


class CappedCheckRunPlanRule(Protocol):
    """A rule a capped check run plan must pass. Check returns its problems, or none."""

    def check(self, item: CappedCheckRunPlan) -> list[str]: ...


@dataclass
class CappedCheckRunPlanCodeLengthRule:
    max_length: int

    def check(self, item: CappedCheckRunPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCheckRunPlanRequiredPartitionRule:
    message: str

    def check(self, item: CappedCheckRunPlan) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCheckRunPlanRequiredNameRule:
    message: str

    def check(self, item: CappedCheckRunPlan) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCheckRunPlanBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: CappedCheckRunPlan) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedCheckRunPlanPartitionLengthRule:
    max_length: int

    def check(self, item: CappedCheckRunPlan) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCheckRunPlanAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: CappedCheckRunPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is inconsistent"]
        return []


@dataclass
class CappedCheckRunPlanValidator:
    """Runs every rule of a capped check run plan."""

    rules: list[CappedCheckRunPlanRule]

    def validate(self, item: CappedCheckRunPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedCheckRunPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCheckRunPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_check_run_plan_validator() -> CappedCheckRunPlanValidator:
    return CappedCheckRunPlanValidator(
        rules=[CappedCheckRunPlanCodeLengthRule(max_length=255), CappedCheckRunPlanRequiredPartitionRule(message="capped check run plan needs this field"), CappedCheckRunPlanRequiredNameRule(message="capped check run plan needs a value"), CappedCheckRunPlanBatchSizeRangeRule(min=80, max=86400), CappedCheckRunPlanPartitionLengthRule(max_length=16), CappedCheckRunPlanAllowedLocaleRule(allowed=[])],
    )


class CappedCheckRunPlanStore(Protocol):
    """Keeps capped check run plans by code."""

    def find(self, code: str) -> CappedCheckRunPlan | None: ...

    def save(self, item: CappedCheckRunPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedCheckRunPlan]: ...


@dataclass
class MemoryCappedCheckRunPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedCheckRunPlan]
    order: list[str]

    def find(self, code: str) -> CappedCheckRunPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedCheckRunPlan) -> None:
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

    def list(self) -> list[CappedCheckRunPlan]:
        out: list[CappedCheckRunPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_check_run_plan_store() -> CappedCheckRunPlanStore:
    return MemoryCappedCheckRunPlanStore(items={}, order=[])


@dataclass
class CachedCappedCheckRunPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedCheckRunPlanStore
    entries: dict[str, CappedCheckRunPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedCheckRunPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedCheckRunPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedCheckRunPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedCheckRunPlan]:
        return self.inner.list()


def new_cached_capped_check_run_plan_store(
    inner: MemoryCappedCheckRunPlanStore,
    ttl: int,
    clock: Clock,
) -> CappedCheckRunPlanStore:
    return CachedCappedCheckRunPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedCheckRunPlanQuery:
    """Selects capped check run plans. Empty fields match all."""

    locale: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedCheckRunPlan) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedCheckRunPlan]) -> list[CappedCheckRunPlan]:
        matched: list[CappedCheckRunPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_check_run_plans(
    store: CappedCheckRunPlanStore,
    query: CappedCheckRunPlanQuery,
) -> list[CappedCheckRunPlan]:
    return query.apply(store.list())


class CappedCheckRunPlanStep(Protocol):
    """One step of the capped check run plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedCheckRunPlan, value: float) -> float: ...


@dataclass
class MinimumCappedCheckRunPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedCheckRunPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCappedCheckRunPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedCheckRunPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingCappedCheckRunPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedCheckRunPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCappedCheckRunPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedCheckRunPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCappedCheckRunPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedCheckRunPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedCheckRunPlanEngine:
    """Runs the capped check run plan steps in order and keeps a trace of each."""

    steps: list[CappedCheckRunPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedCheckRunPlan) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[CappedCheckRunPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_check_run_plan_engine(flags: Registry) -> CappedCheckRunPlanEngine:
    return CappedCheckRunPlanEngine(
        steps=[MinimumCappedCheckRunPlanAdjuster(minimum=33.2), TieredCappedCheckRunPlanAdjuster(bounds=[1016.0, 1608.0, 6015.0, 8170.0], rates=[0.91, 1.09, 1.02, 0.95]), RoundingCappedCheckRunPlanAdjuster(step=5.0), FlaggedCappedCheckRunPlanAdjuster(flags=flags, flag="capped-check-run-plan-batched", percent=2.0), PercentCappedCheckRunPlanAdjuster(percent=16.7)],
        trace=[],
        floor=0.8,
        ceiling=30025.6,
    )


@dataclass
class CappedCheckRunPlanReport:
    """Totals of capped check run plans by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_capped_check_run_plan_report(
    title: str,
    items: list[CappedCheckRunPlan],
    clock: Clock,
) -> CappedCheckRunPlanReport:
    groups: dict[str, list[CappedCheckRunPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedCheckRunPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return CappedCheckRunPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedCheckRunPlanDesk:
    """Moves capped check run plans through their life cycle and keeps a journal of what it did."""

    store: CappedCheckRunPlanStore
    validator: CappedCheckRunPlanValidator
    clock: Clock
    journal: list[str]
    engine: CappedCheckRunPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped check run plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedCheckRunPlanStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped check run plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedCheckRunPlanStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped check run plan {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_capped_check_run_plan_desk(
    store: CappedCheckRunPlanStore,
    clock: Clock,
    flags: Registry,
) -> CappedCheckRunPlanDesk:
    return CappedCheckRunPlanDesk(
        store=store,
        validator=default_capped_check_run_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_check_run_plan_engine(flags),
    )


def capped_check_run_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def capped_check_run_plan_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
