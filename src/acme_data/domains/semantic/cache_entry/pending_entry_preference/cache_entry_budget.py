"""Cache entry budgets: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class CacheEntryBudgetStatus(StrEnum):
    """Where a cache entry budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CacheEntryBudget:
    """A cache entry budget. Its code is unique within a tenant."""

    code: str
    name: str
    tags: list[str]
    description: str
    ceiling: float
    status: CacheEntryBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CacheEntryBudgetStatus) -> bool:
        match self.status:
            case CacheEntryBudgetStatus.PROPOSED:
                return next_ == CacheEntryBudgetStatus.REJECTED
            case CacheEntryBudgetStatus.APPROVED:
                return next_ == CacheEntryBudgetStatus.REJECTED
            case CacheEntryBudgetStatus.REJECTED:
                match next_:
                    case CacheEntryBudgetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'cache entry budget'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.ceiling

    def copy(self) -> CacheEntryBudget:
        return CacheEntryBudget(
            code=self.code,
            name=self.name,
            tags=self.tags,
            description=self.description,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cache_entry_budget(code: str, name: str) -> CacheEntryBudget:
    """Starts a cache entry budget in status proposed."""
    return CacheEntryBudget(
        code=code,
        name=name,
        tags=[],
        description="",
        ceiling=0.0,
        status=CacheEntryBudgetStatus.PROPOSED,
    )


class CacheEntryBudgetRule(Protocol):
    """A rule a cache entry budget must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryBudget) -> list[str]: ...


@dataclass
class CacheEntryBudgetRequiredDescriptionRule:
    message: str

    def check(self, item: CacheEntryBudget) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryBudgetTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: CacheEntryBudget) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class CacheEntryBudgetCodeLengthRule:
    max_length: int

    def check(self, item: CacheEntryBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryBudgetCodePrefixRule:
    prefix: str

    def check(self, item: CacheEntryBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CacheEntryBudgetCeilingRangeRule:
    min: float
    max: float

    def check(self, item: CacheEntryBudget) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CacheEntryBudgetRequiredCodeRule:
    message: str

    def check(self, item: CacheEntryBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryBudgetValidator:
    """Runs every rule of a cache entry budget."""

    rules: list[CacheEntryBudgetRule]

    def validate(self, item: CacheEntryBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CacheEntryBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_budget_validator() -> CacheEntryBudgetValidator:
    return CacheEntryBudgetValidator(
        rules=[CacheEntryBudgetRequiredDescriptionRule(message="cache entry budget needs a value"), CacheEntryBudgetTagsLimitRule(max_count=86400, banned=["pending", "adaptive", "capped"]), CacheEntryBudgetCodeLengthRule(max_length=32), CacheEntryBudgetCodePrefixRule(prefix="REF"), CacheEntryBudgetCeilingRangeRule(min=8.4, max=3848.6), CacheEntryBudgetRequiredCodeRule(message="cache entry budget needs an entry")],
    )


class CacheEntryBudgetFactor(Protocol):
    """One step of the cache entry budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryBudget, value: float) -> float: ...


@dataclass
class NameCacheEntryBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CacheEntryBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CacheEntryBudgetCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: CacheEntryBudget, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class CapCacheEntryBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntryBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredCacheEntryBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CacheEntryBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCacheEntryBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntryBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CacheEntryBudgetEngine:
    """Runs the cache entry budget steps in order and keeps a trace of each."""

    steps: list[CacheEntryBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CacheEntryBudget) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cache_entry_budget_engine() -> CacheEntryBudgetEngine:
    return CacheEntryBudgetEngine(
        steps=[NameCacheEntryBudgetAdjuster(factors={"central": 1.0, "retail": 1.15}), CacheEntryBudgetCeilingOffsetAdjuster(weight=1.25), CapCacheEntryBudgetAdjuster(cap=12849.0), TieredCacheEntryBudgetAdjuster(bounds=[3142.0, 6689.0, 8283.0], rates=[0.9, 1.12, 0.88]), MinimumCacheEntryBudgetAdjuster(minimum=11.0)],
        trace=[],
        floor=4.5,
        ceiling=85806.4,
    )


@dataclass
class CacheEntryBudgetView:
    """How screens and exports show a cache entry budget."""

    code: str
    name_text: str
    description_text: str
    ceiling: str
    status_label: str


def to_cache_entry_budget_view(item: CacheEntryBudget) -> CacheEntryBudgetView:
    return CacheEntryBudgetView(
        code=item.code,
        name_text=truncate(item.name, 64),
        description_text=truncate(item.description, 120),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_budget_views(items: list[CacheEntryBudget]) -> list[CacheEntryBudgetView]:
    views: list[CacheEntryBudgetView] = []
    for item in items:
        views.append(to_cache_entry_budget_view(item))
    return views


def sum_cache_entry_budget_view(view: CacheEntryBudgetView) -> float:
    parsed_ceiling = float(view.ceiling)
    return parsed_ceiling


def merge_cache_entry_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_cache_entry_budget(score: float) -> str:
    """Names the band a cache entry budget score falls in."""
    if score < 13.5:
        return "low"
    if score < 75.1:
        return "high"
    if score < 89.9:
        return "medium"
    if score < 98.6:
        return "elevated"
    return "watch"


def cache_entry_budget_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
