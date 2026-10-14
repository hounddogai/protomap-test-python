"""Default warehouse credit budgets: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultWarehouseCreditBudgetStatus(StrEnum):
    """Where a default warehouse credit budget is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultWarehouseCreditBudget:
    """A default warehouse credit budget. Its code is unique within a tenant."""

    code: str
    name: str
    budget: float
    attempts: int
    dataset_id: str
    feature_name: str
    attributes: dict[str, str]
    weight: float
    summary: str
    status: DefaultWarehouseCreditBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultWarehouseCreditBudgetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultWarehouseCreditBudgetStatus) -> bool:
        match self.status:
            case DefaultWarehouseCreditBudgetStatus.NEW:
                match next_:
                    case DefaultWarehouseCreditBudgetStatus.DONE:
                        return True
                return False
            case DefaultWarehouseCreditBudgetStatus.QUEUED:
                return next_ == DefaultWarehouseCreditBudgetStatus.RUNNING or next_ == DefaultWarehouseCreditBudgetStatus.FAILED
            case DefaultWarehouseCreditBudgetStatus.RUNNING:
                match next_:
                    case DefaultWarehouseCreditBudgetStatus.DONE | DefaultWarehouseCreditBudgetStatus.FAILED:
                        return True
                return False
            case DefaultWarehouseCreditBudgetStatus.DONE:
                return next_ == DefaultWarehouseCreditBudgetStatus.FAILED
        return False

    def move_to(self, next_: DefaultWarehouseCreditBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default warehouse credit budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_exposure(self) -> float:
        return round(self.weight + float(self.attempts), 2)

    def copy(self) -> DefaultWarehouseCreditBudget:
        return DefaultWarehouseCreditBudget(
            code=self.code,
            name=self.name,
            budget=self.budget,
            attempts=self.attempts,
            dataset_id=self.dataset_id,
            feature_name=self.feature_name,
            attributes=self.attributes,
            weight=self.weight,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_warehouse_credit_budget(code: str, name: str) -> DefaultWarehouseCreditBudget:
    """Starts a default warehouse credit budget in status new."""
    return DefaultWarehouseCreditBudget(
        code=code,
        name=name,
        budget=0.0,
        attempts=0,
        dataset_id="",
        feature_name="",
        attributes={},
        weight=0.0,
        summary="",
        status=DefaultWarehouseCreditBudgetStatus.NEW,
    )


class DefaultWarehouseCreditBudgetRule(Protocol):
    """A rule a default warehouse credit budget must pass. Check returns its problems, or none."""

    def check(self, item: DefaultWarehouseCreditBudget) -> list[str]: ...


@dataclass
class DefaultWarehouseCreditBudgetAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: DefaultWarehouseCreditBudget) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultWarehouseCreditBudgetRequiredDatasetIdRule:
    message: str

    def check(self, item: DefaultWarehouseCreditBudget) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultWarehouseCreditBudgetCodePrefixRule:
    prefix: str

    def check(self, item: DefaultWarehouseCreditBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultWarehouseCreditBudgetFeatureNameLengthRule:
    max_length: int

    def check(self, item: DefaultWarehouseCreditBudget) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultWarehouseCreditBudgetRequiredFeatureNameRule:
    message: str

    def check(self, item: DefaultWarehouseCreditBudget) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultWarehouseCreditBudgetValidator:
    """Runs every rule of a default warehouse credit budget."""

    rules: list[DefaultWarehouseCreditBudgetRule]

    def validate(self, item: DefaultWarehouseCreditBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultWarehouseCreditBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultWarehouseCreditBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_warehouse_credit_budget_validator() -> DefaultWarehouseCreditBudgetValidator:
    return DefaultWarehouseCreditBudgetValidator(
        rules=[DefaultWarehouseCreditBudgetAttemptsRangeRule(min=64, max=80), DefaultWarehouseCreditBudgetRequiredDatasetIdRule(message="default warehouse credit budget needs a value"), DefaultWarehouseCreditBudgetCodePrefixRule(prefix="OPS"), DefaultWarehouseCreditBudgetFeatureNameLengthRule(max_length=120), DefaultWarehouseCreditBudgetRequiredFeatureNameRule(message="default warehouse credit budget needs this field")],
    )


class DefaultWarehouseCreditBudgetStore(Protocol):
    """Keeps default warehouse credit budgets by code."""

    def find(self, code: str) -> DefaultWarehouseCreditBudget | None: ...

    def save(self, item: DefaultWarehouseCreditBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultWarehouseCreditBudget]: ...


@dataclass
class MemoryDefaultWarehouseCreditBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultWarehouseCreditBudget]
    order: list[str]

    def find(self, code: str) -> DefaultWarehouseCreditBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultWarehouseCreditBudget) -> None:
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

    def list(self) -> list[DefaultWarehouseCreditBudget]:
        out: list[DefaultWarehouseCreditBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_warehouse_credit_budget_store() -> DefaultWarehouseCreditBudgetStore:
    return MemoryDefaultWarehouseCreditBudgetStore(items={}, order=[])


@dataclass
class CachedDefaultWarehouseCreditBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultWarehouseCreditBudgetStore
    entries: dict[str, DefaultWarehouseCreditBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultWarehouseCreditBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultWarehouseCreditBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultWarehouseCreditBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultWarehouseCreditBudget]:
        return self.inner.list()


def new_cached_default_warehouse_credit_budget_store(
    inner: MemoryDefaultWarehouseCreditBudgetStore,
    ttl: int,
    clock: Clock,
) -> DefaultWarehouseCreditBudgetStore:
    return CachedDefaultWarehouseCreditBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultWarehouseCreditBudgetQuery:
    """Selects default warehouse credit budgets. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultWarehouseCreditBudget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultWarehouseCreditBudget]) -> list[DefaultWarehouseCreditBudget]:
        matched: list[DefaultWarehouseCreditBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_warehouse_credit_budgets(
    store: DefaultWarehouseCreditBudgetStore,
    query: DefaultWarehouseCreditBudgetQuery,
) -> list[DefaultWarehouseCreditBudget]:
    return query.apply(store.list())


class DefaultWarehouseCreditBudgetModifier(Protocol):
    """One step of the default warehouse credit budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultWarehouseCreditBudget, value: float) -> float: ...


@dataclass
class FlaggedDefaultWarehouseCreditBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultWarehouseCreditBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentDefaultWarehouseCreditBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultWarehouseCreditBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultWarehouseCreditBudgetAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: DefaultWarehouseCreditBudget, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class DefaultWarehouseCreditBudgetEngine:
    """Runs the default warehouse credit budget steps in order and keeps a trace of each."""

    steps: list[DefaultWarehouseCreditBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultWarehouseCreditBudget) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[DefaultWarehouseCreditBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_warehouse_credit_budget_engine(flags: Registry) -> DefaultWarehouseCreditBudgetEngine:
    return DefaultWarehouseCreditBudgetEngine(
        steps=[FlaggedDefaultWarehouseCreditBudgetAdjuster(flags=flags, flag="default-warehouse-credit-budget-weighted", percent=-8.5), PercentDefaultWarehouseCreditBudgetAdjuster(percent=17.3), DefaultWarehouseCreditBudgetAttemptsOffsetAdjuster(weight=0.38)],
        trace=[],
        floor=3.3,
        ceiling=24370.5,
    )


@dataclass
class DefaultWarehouseCreditBudgetReport:
    """Totals of default warehouse credit budgets by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_default_warehouse_credit_budget_report(
    title: str,
    items: list[DefaultWarehouseCreditBudget],
    clock: Clock,
) -> DefaultWarehouseCreditBudgetReport:
    groups: dict[str, list[DefaultWarehouseCreditBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultWarehouseCreditBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return DefaultWarehouseCreditBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultWarehouseCreditBudgetService:
    """Moves default warehouse credit budgets through their life cycle and keeps a journal of what it did."""

    store: DefaultWarehouseCreditBudgetStore
    validator: DefaultWarehouseCreditBudgetValidator
    clock: Clock
    journal: list[str]
    engine: DefaultWarehouseCreditBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default warehouse credit budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultWarehouseCreditBudgetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default warehouse credit budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultWarehouseCreditBudgetStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default warehouse credit budget {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_default_warehouse_credit_budget_service(
    store: DefaultWarehouseCreditBudgetStore,
    clock: Clock,
    flags: Registry,
) -> DefaultWarehouseCreditBudgetService:
    return DefaultWarehouseCreditBudgetService(
        store=store,
        validator=default_default_warehouse_credit_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_default_warehouse_credit_budget_engine(flags),
    )


def default_warehouse_credit_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def default_warehouse_credit_budget_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_default_warehouse_credit_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-warehouse-credit-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
