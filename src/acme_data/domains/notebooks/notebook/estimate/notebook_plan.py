"""Notebook plans: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class NotebookPlanStatus(StrEnum):
    """Where a notebook plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class NotebookPlan:
    """A notebook plan. Its code is unique within a tenant."""

    code: str
    name: str
    locale: str
    segment: str
    created_at: int
    currency: str
    tags: list[str]
    freshness_hours: int
    status: NotebookPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: NotebookPlanStatus) -> bool:
        match self.status:
            case NotebookPlanStatus.PROPOSED:
                match next_:
                    case NotebookPlanStatus.APPROVED | NotebookPlanStatus.WITHDRAWN:
                        return True
                return False
            case NotebookPlanStatus.APPROVED:
                match next_:
                    case NotebookPlanStatus.REJECTED:
                        return True
                return False
            case NotebookPlanStatus.REJECTED:
                match next_:
                    case NotebookPlanStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'notebook plan'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(float(self.created_at) + float(self.freshness_hours), 2)

    def copy(self) -> NotebookPlan:
        return NotebookPlan(
            code=self.code,
            name=self.name,
            locale=self.locale,
            segment=self.segment,
            created_at=self.created_at,
            currency=self.currency,
            tags=self.tags,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_notebook_plan(code: str, name: str) -> NotebookPlan:
    """Starts a notebook plan in status proposed."""
    return NotebookPlan(
        code=code,
        name=name,
        locale="",
        segment="",
        created_at=0,
        currency="",
        tags=[],
        freshness_hours=0,
        status=NotebookPlanStatus.PROPOSED,
    )


class NotebookPlanRule(Protocol):
    """A rule a notebook plan must pass. Check returns its problems, or none."""

    def check(self, item: NotebookPlan) -> list[str]: ...


@dataclass
class NotebookPlanFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: NotebookPlan) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class NotebookPlanRequiredCodeRule:
    message: str

    def check(self, item: NotebookPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookPlanTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: NotebookPlan) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class NotebookPlanRequiredNameRule:
    message: str

    def check(self, item: NotebookPlan) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookPlanAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: NotebookPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is stale"]
        return []


@dataclass
class NotebookPlanValidator:
    """Runs every rule of a notebook plan."""

    rules: list[NotebookPlanRule]

    def validate(self, item: NotebookPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_plan_validator() -> NotebookPlanValidator:
    return NotebookPlanValidator(
        rules=[NotebookPlanFreshnessHoursRangeRule(min=16, max=32), NotebookPlanRequiredCodeRule(message="notebook plan needs a value"), NotebookPlanTagsLimitRule(max_count=80, banned=["batched"]), NotebookPlanRequiredNameRule(message="notebook plan needs this field"), NotebookPlanAllowedLocaleRule(allowed=["adaptive", "strict"])],
    )


class NotebookPlanStore(Protocol):
    """Keeps notebook plans by code."""

    def find(self, code: str) -> NotebookPlan | None: ...

    def save(self, item: NotebookPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookPlan]: ...


@dataclass
class MemoryNotebookPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookPlan]
    order: list[str]

    def find(self, code: str) -> NotebookPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookPlan) -> None:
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

    def list(self) -> list[NotebookPlan]:
        out: list[NotebookPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_plan_store() -> NotebookPlanStore:
    return MemoryNotebookPlanStore(items={}, order=[])


@dataclass
class CachedNotebookPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookPlanStore
    entries: dict[str, NotebookPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookPlan]:
        return self.inner.list()


def new_cached_notebook_plan_store(inner: MemoryNotebookPlanStore, ttl: int, clock: Clock) -> NotebookPlanStore:
    return CachedNotebookPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookPlanQuery:
    """Selects notebook plans. Empty fields match all."""

    locale: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookPlan) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookPlan]) -> list[NotebookPlan]:
        matched: list[NotebookPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_plans(store: NotebookPlanStore, query: NotebookPlanQuery) -> list[NotebookPlan]:
    return query.apply(store.list())


class NotebookPlanFactor(Protocol):
    """One step of the notebook plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookPlan, value: float) -> float: ...


@dataclass
class LocaleNotebookPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: NotebookPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumNotebookPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: NotebookPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingNotebookPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: NotebookPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NotebookPlanFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: NotebookPlan, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class CapNotebookPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: NotebookPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NotebookPlanEngine:
    """Runs the notebook plan steps in order and keeps a trace of each."""

    steps: list[NotebookPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: NotebookPlan) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[NotebookPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_notebook_plan_engine() -> NotebookPlanEngine:
    return NotebookPlanEngine(
        steps=[LocaleNotebookPlanAdjuster(factors={"central": 1.38, "west": 1.37}), MinimumNotebookPlanAdjuster(minimum=38.9), RoundingNotebookPlanAdjuster(step=0.05), NotebookPlanFreshnessHoursOffsetAdjuster(weight=1.9), CapNotebookPlanAdjuster(cap=27285.0)],
        trace=[],
        floor=3.0,
        ceiling=42888.6,
    )


@dataclass
class NotebookPlanReport:
    """Totals of notebook plans by locale."""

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


def build_notebook_plan_report(title: str, items: list[NotebookPlan], clock: Clock) -> NotebookPlanReport:
    groups: dict[str, list[NotebookPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[NotebookPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return NotebookPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_notebook_plan_code(code: str) -> str:
    """Puts a notebook plan code in its canonical NP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("NP-"):
        return clean
    return f"NP-{clean.replace(' ', '-')}"


def notebook_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65059.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65059.0:
            break
        spent += amount
        accepted += 1
    return accepted


def notebook_plan_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def notebook_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
