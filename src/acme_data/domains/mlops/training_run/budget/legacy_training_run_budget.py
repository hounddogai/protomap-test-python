"""Legacy training run budgets: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyTrainingRunBudgetStatus(StrEnum):
    """Where a legacy training run budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyTrainingRunBudget:
    """A legacy training run budget as the training run team keeps it."""

    code: str
    name: str
    cost: float
    segment: str
    null_ratio: float
    capacity: int
    timezone: str
    owner_team: str
    attributes: dict[str, str]
    summary: str
    status: LegacyTrainingRunBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyTrainingRunBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyTrainingRunBudgetStatus) -> bool:
        match self.status:
            case LegacyTrainingRunBudgetStatus.PROPOSED:
                match next_:
                    case LegacyTrainingRunBudgetStatus.WITHDRAWN:
                        return True
                return False
            case LegacyTrainingRunBudgetStatus.APPROVED:
                return next_ == LegacyTrainingRunBudgetStatus.REJECTED or next_ == LegacyTrainingRunBudgetStatus.WITHDRAWN
            case LegacyTrainingRunBudgetStatus.REJECTED:
                return next_ == LegacyTrainingRunBudgetStatus.WITHDRAWN
        return False

    def move_to(self, next_: LegacyTrainingRunBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy training run budget {self.code} cannot move from {self.status} to {next_}")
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

    def weighted_load(self) -> float:
        return round(self.null_ratio - float(self.capacity), 2)

    def copy(self) -> LegacyTrainingRunBudget:
        return LegacyTrainingRunBudget(
            code=self.code,
            name=self.name,
            cost=self.cost,
            segment=self.segment,
            null_ratio=self.null_ratio,
            capacity=self.capacity,
            timezone=self.timezone,
            owner_team=self.owner_team,
            attributes=self.attributes,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_legacy_training_run_budget(code: str, name: str) -> LegacyTrainingRunBudget:
    """Starts a legacy training run budget in status proposed."""
    return LegacyTrainingRunBudget(
        code=code,
        name=name,
        cost=0.0,
        segment="",
        null_ratio=0.0,
        capacity=0,
        timezone="",
        owner_team="",
        attributes={},
        summary="",
        status=LegacyTrainingRunBudgetStatus.PROPOSED,
    )


class LegacyTrainingRunBudgetRule(Protocol):
    """A rule a legacy training run budget must pass. Check returns its problems, or none."""

    def check(self, item: LegacyTrainingRunBudget) -> list[str]: ...


@dataclass
class LegacyTrainingRunBudgetSegmentLengthRule:
    max_length: int

    def check(self, item: LegacyTrainingRunBudget) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTrainingRunBudgetTimezoneLengthRule:
    max_length: int

    def check(self, item: LegacyTrainingRunBudget) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTrainingRunBudgetRequiredCodeRule:
    message: str

    def check(self, item: LegacyTrainingRunBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyTrainingRunBudgetNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: LegacyTrainingRunBudget) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyTrainingRunBudgetCostRangeRule:
    min: float
    max: float

    def check(self, item: LegacyTrainingRunBudget) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyTrainingRunBudgetCapacityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyTrainingRunBudget) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyTrainingRunBudgetValidator:
    """Runs every rule of a legacy training run budget."""

    rules: list[LegacyTrainingRunBudgetRule]

    def validate(self, item: LegacyTrainingRunBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyTrainingRunBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyTrainingRunBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_training_run_budget_validator() -> LegacyTrainingRunBudgetValidator:
    return LegacyTrainingRunBudgetValidator(
        rules=[LegacyTrainingRunBudgetSegmentLengthRule(max_length=64), LegacyTrainingRunBudgetTimezoneLengthRule(max_length=16), LegacyTrainingRunBudgetRequiredCodeRule(message="legacy training run budget needs this field"), LegacyTrainingRunBudgetNullRatioRangeRule(min=2.7, max=608.7), LegacyTrainingRunBudgetCostRangeRule(min=1.4, max=2700.7), LegacyTrainingRunBudgetCapacityRangeRule(min=64, max=1000)],
    )


class LegacyTrainingRunBudgetStore(Protocol):
    """Keeps legacy training run budgets by code."""

    def find(self, code: str) -> LegacyTrainingRunBudget | None: ...

    def save(self, item: LegacyTrainingRunBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyTrainingRunBudget]: ...


@dataclass
class MemoryLegacyTrainingRunBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyTrainingRunBudget]
    order: list[str]

    def find(self, code: str) -> LegacyTrainingRunBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyTrainingRunBudget) -> None:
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

    def list(self) -> list[LegacyTrainingRunBudget]:
        out: list[LegacyTrainingRunBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_training_run_budget_store() -> LegacyTrainingRunBudgetStore:
    return MemoryLegacyTrainingRunBudgetStore(items={}, order=[])


@dataclass
class CachedLegacyTrainingRunBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyTrainingRunBudgetStore
    entries: dict[str, LegacyTrainingRunBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyTrainingRunBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyTrainingRunBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyTrainingRunBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyTrainingRunBudget]:
        return self.inner.list()


def new_cached_legacy_training_run_budget_store(
    inner: MemoryLegacyTrainingRunBudgetStore,
    ttl: int,
    clock: Clock,
) -> LegacyTrainingRunBudgetStore:
    return CachedLegacyTrainingRunBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyTrainingRunBudgetQuery:
    """Selects legacy training run budgets. Empty fields match all."""

    segment: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyTrainingRunBudget) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyTrainingRunBudget]) -> list[LegacyTrainingRunBudget]:
        matched: list[LegacyTrainingRunBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_training_run_budgets(
    store: LegacyTrainingRunBudgetStore,
    query: LegacyTrainingRunBudgetQuery,
) -> list[LegacyTrainingRunBudget]:
    return query.apply(store.list())


@dataclass
class LegacyTrainingRunBudgetView:
    """How screens and exports show a legacy training run budget."""

    code: str
    name: str
    cost: str
    segment_text: str
    null_ratio_text: str
    capacity: str
    timezone: str
    owner_team: str
    summary: str
    status_label: str


def to_legacy_training_run_budget_view(item: LegacyTrainingRunBudget) -> LegacyTrainingRunBudgetView:
    return LegacyTrainingRunBudgetView(
        code=item.code,
        name=item.name,
        cost=format(item.cost, ".2f"),
        segment_text=item.segment,
        null_ratio_text=format(item.null_ratio, ".2f"),
        capacity=str(item.capacity),
        timezone=item.timezone,
        owner_team=truncate(item.owner_team, 80),
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_training_run_budget_views(items: list[LegacyTrainingRunBudget]) -> list[LegacyTrainingRunBudgetView]:
    views: list[LegacyTrainingRunBudgetView] = []
    for item in items:
        views.append(to_legacy_training_run_budget_view(item))
    return views


def sum_legacy_training_run_budget_view(view: LegacyTrainingRunBudgetView) -> float:
    parsed_cost = float(view.cost)
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_capacity = int(view.capacity)
    return parsed_cost + parsed_null_ratio + float(parsed_capacity)


@dataclass
class LegacyTrainingRunBudgetReport:
    """Totals of legacy training run budgets by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_legacy_training_run_budget_report(
    title: str,
    items: list[LegacyTrainingRunBudget],
    clock: Clock,
) -> LegacyTrainingRunBudgetReport:
    groups: dict[str, list[LegacyTrainingRunBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyTrainingRunBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return LegacyTrainingRunBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_training_run_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_legacy_training_run_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-training-run-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_training_run_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23476.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23476.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_training_run_budget_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
