"""Feature view budgets: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.ledger.shadow_batch import normalize_shadow_batch_code
from acme_data.domains.mlops.shadow.ledger.shadow_ledger import ShadowLedger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FeatureViewBudgetStatus(StrEnum):
    """Where a feature view budget is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FeatureViewBudget:
    """One feature view budget, with what the planners need to act on it."""

    code: str
    name: str
    limit: int
    priority: int
    reviewer: str
    tags: list[str]
    retries: int
    status: FeatureViewBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewBudgetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewBudgetStatus) -> bool:
        match self.status:
            case FeatureViewBudgetStatus.PLANNED:
                match next_:
                    case FeatureViewBudgetStatus.SCHEDULED:
                        return True
                return False
            case FeatureViewBudgetStatus.SCHEDULED:
                return next_ == FeatureViewBudgetStatus.IN_PROGRESS or next_ == FeatureViewBudgetStatus.CANCELLED
            case FeatureViewBudgetStatus.IN_PROGRESS:
                return next_ == FeatureViewBudgetStatus.COMPLETED or next_ == FeatureViewBudgetStatus.CANCELLED
            case FeatureViewBudgetStatus.COMPLETED:
                match next_:
                    case FeatureViewBudgetStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FeatureViewBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(float(self.retries) + float(self.priority), 2)

    def copy(self) -> FeatureViewBudget:
        return FeatureViewBudget(
            code=self.code,
            name=self.name,
            limit=self.limit,
            priority=self.priority,
            reviewer=self.reviewer,
            tags=self.tags,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_feature_view_budget(code: str, name: str) -> FeatureViewBudget:
    """Starts a feature view budget in status planned."""
    return FeatureViewBudget(
        code=code,
        name=name,
        limit=0,
        priority=0,
        reviewer="",
        tags=[],
        retries=0,
        status=FeatureViewBudgetStatus.PLANNED,
    )


class FeatureViewBudgetRule(Protocol):
    """A rule a feature view budget must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewBudget) -> list[str]: ...


@dataclass
class FeatureViewBudgetAllowedNameRule:
    allowed: list[str]

    def check(self, item: FeatureViewBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class FeatureViewBudgetRetriesRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewBudget) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewBudgetLimitRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewBudget) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewBudgetCodePrefixRule:
    prefix: str

    def check(self, item: FeatureViewBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FeatureViewBudgetRequiredNameRule:
    message: str

    def check(self, item: FeatureViewBudget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewBudgetValidator:
    """Runs every rule of a feature view budget."""

    rules: list[FeatureViewBudgetRule]

    def validate(self, item: FeatureViewBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FeatureViewBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_budget_validator() -> FeatureViewBudgetValidator:
    return FeatureViewBudgetValidator(
        rules=[FeatureViewBudgetAllowedNameRule(allowed=["legacy"]), FeatureViewBudgetRetriesRangeRule(min=80, max=255), FeatureViewBudgetLimitRangeRule(min=16, max=86400), FeatureViewBudgetCodePrefixRule(prefix="REF"), FeatureViewBudgetRequiredNameRule(message="feature view budget needs an entry")],
    )


class FeatureViewBudgetStore(Protocol):
    """Keeps feature view budgets by code."""

    def find(self, code: str) -> FeatureViewBudget | None: ...

    def save(self, item: FeatureViewBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewBudget]: ...


@dataclass
class MemoryFeatureViewBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewBudget]
    order: list[str]

    def find(self, code: str) -> FeatureViewBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewBudget) -> None:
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

    def list(self) -> list[FeatureViewBudget]:
        out: list[FeatureViewBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_budget_store() -> FeatureViewBudgetStore:
    return MemoryFeatureViewBudgetStore(items={}, order=[])


@dataclass
class CachedFeatureViewBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewBudgetStore
    entries: dict[str, FeatureViewBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewBudget]:
        return self.inner.list()


def new_cached_feature_view_budget_store(
    inner: MemoryFeatureViewBudgetStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewBudgetStore:
    return CachedFeatureViewBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class FeatureViewBudgetQuery:
    """Selects feature view budgets. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewBudget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewBudget]) -> list[FeatureViewBudget]:
        matched: list[FeatureViewBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_budgets(
    store: FeatureViewBudgetStore,
    query: FeatureViewBudgetQuery,
) -> list[FeatureViewBudget]:
    return query.apply(store.list())


class FeatureViewBudgetModifier(Protocol):
    """One step of the feature view budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewBudget, value: float) -> float: ...


@dataclass
class FlaggedFeatureViewBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FeatureViewBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FeatureViewBudgetLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: FeatureViewBudget, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class NameFeatureViewBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: FeatureViewBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingFeatureViewBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentFeatureViewBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FeatureViewBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFeatureViewBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FeatureViewBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FeatureViewBudgetEngine:
    """Runs the feature view budget steps in order and keeps a trace of each."""

    steps: list[FeatureViewBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FeatureViewBudget) -> float:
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

    def evaluate_all(self, items: list[FeatureViewBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_feature_view_budget_engine(flags: Registry) -> FeatureViewBudgetEngine:
    return FeatureViewBudgetEngine(
        steps=[FlaggedFeatureViewBudgetAdjuster(flags=flags, flag="feature-view-budget-default", percent=9.3), FeatureViewBudgetLimitOffsetAdjuster(weight=1.4), NameFeatureViewBudgetAdjuster(factors={"retail": 1.13, "online": 1.3, "central": 0.74}), RoundingFeatureViewBudgetAdjuster(step=5.0), PercentFeatureViewBudgetAdjuster(percent=12.1), CapFeatureViewBudgetAdjuster(cap=19043.0)],
        trace=[],
        floor=2.1,
        ceiling=21121.4,
    )


@dataclass
class FeatureViewBudgetReport:
    """Totals of feature view budgets by name."""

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


def build_feature_view_budget_report(
    title: str,
    items: list[FeatureViewBudget],
    clock: Clock,
) -> FeatureViewBudgetReport:
    groups: dict[str, list[FeatureViewBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FeatureViewBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return FeatureViewBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FeatureViewBudgetWorkflow:
    """Moves feature view budgets through their life cycle and keeps a journal of what it did."""

    store: FeatureViewBudgetStore
    validator: FeatureViewBudgetValidator
    clock: Clock
    journal: list[str]
    engine: FeatureViewBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(FeatureViewBudgetStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FeatureViewBudgetStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view budget {code} not found")
        result = self.engine.compute(item)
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


def new_feature_view_budget_workflow(
    store: FeatureViewBudgetStore,
    clock: Clock,
    flags: Registry,
) -> FeatureViewBudgetWorkflow:
    return FeatureViewBudgetWorkflow(
        store=store,
        validator=default_feature_view_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_feature_view_budget_engine(flags),
    )


def classify_feature_view_budget(score: float) -> str:
    """Names the band a feature view budget score falls in."""
    if score < 25.9:
        return "low"
    if score < 79.5:
        return "critical"
    return "elevated"


def feature_view_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_shadow_ledgers_for_budget(items: list[ShadowLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_feature_view_budgets_from_ledger(items: list[ShadowLedger]) -> list[FeatureViewBudget]:
    out: list[FeatureViewBudget] = []
    for item in items:
        derived = new_feature_view_budget(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def estimate_feature_view_budget(item: FeatureViewBudget) -> str:
    return normalize_shadow_batch_code(item.code)
