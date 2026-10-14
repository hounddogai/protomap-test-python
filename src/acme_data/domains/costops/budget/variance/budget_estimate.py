"""Budget estimates: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class BudgetEstimateStatus(StrEnum):
    """Where a budget estimate is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BudgetEstimate:
    """One budget estimate, with what the planners need to act on it."""

    code: str
    label: str
    retries: int
    score: float
    archived: bool
    tags: list[str]
    summary: str
    region: str
    category: str
    maximum: float
    status: BudgetEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetEstimateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BudgetEstimateStatus) -> bool:
        match self.status:
            case BudgetEstimateStatus.IDLE:
                match next_:
                    case BudgetEstimateStatus.DRAINING:
                        return True
                return False
            case BudgetEstimateStatus.WARMING:
                return next_ == BudgetEstimateStatus.DRAINING or next_ == BudgetEstimateStatus.STOPPED
            case BudgetEstimateStatus.READY:
                return next_ == BudgetEstimateStatus.DRAINING or next_ == BudgetEstimateStatus.STOPPED
            case BudgetEstimateStatus.DRAINING:
                match next_:
                    case BudgetEstimateStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'budget estimate'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_total(self) -> float:
        return round(self.maximum + self.score, 2)

    def copy(self) -> BudgetEstimate:
        return BudgetEstimate(
            code=self.code,
            label=self.label,
            retries=self.retries,
            score=self.score,
            archived=self.archived,
            tags=self.tags,
            summary=self.summary,
            region=self.region,
            category=self.category,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_budget_estimate(code: str, label: str) -> BudgetEstimate:
    """Starts a budget estimate in status idle."""
    return BudgetEstimate(
        code=code,
        label=label,
        retries=0,
        score=0.0,
        archived=False,
        tags=[],
        summary="",
        region="",
        category="",
        maximum=0.0,
        status=BudgetEstimateStatus.IDLE,
    )


class BudgetEstimateRule(Protocol):
    """A rule a budget estimate must pass. Check returns its problems, or none."""

    def check(self, item: BudgetEstimate) -> list[str]: ...


@dataclass
class BudgetEstimateRetriesRangeRule:
    min: int
    max: int

    def check(self, item: BudgetEstimate) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class BudgetEstimateArchivedGuardRule:
    limit: int

    def check(self, item: BudgetEstimate) -> list[str]:
        if item.archived and item.retries > self.limit:
            return [f"retries {item.retries} exceeds {self.limit} while archived"]
        return []


@dataclass
class BudgetEstimateCodeLengthRule:
    max_length: int

    def check(self, item: BudgetEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetEstimateValidator:
    """Runs every rule of a budget estimate."""

    rules: list[BudgetEstimateRule]

    def validate(self, item: BudgetEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BudgetEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_estimate_validator() -> BudgetEstimateValidator:
    return BudgetEstimateValidator(
        rules=[BudgetEstimateRetriesRangeRule(min=64, max=80), BudgetEstimateArchivedGuardRule(limit=32), BudgetEstimateCodeLengthRule(max_length=16)],
    )


class BudgetEstimateStore(Protocol):
    """Keeps budget estimates by code."""

    def find(self, code: str) -> BudgetEstimate | None: ...

    def save(self, item: BudgetEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetEstimate]: ...


@dataclass
class MemoryBudgetEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetEstimate]
    order: list[str]

    def find(self, code: str) -> BudgetEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetEstimate) -> None:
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

    def list(self) -> list[BudgetEstimate]:
        out: list[BudgetEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_estimate_store() -> BudgetEstimateStore:
    return MemoryBudgetEstimateStore(items={}, order=[])


@dataclass
class CachedBudgetEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetEstimateStore
    entries: dict[str, BudgetEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetEstimate]:
        return self.inner.list()


def new_cached_budget_estimate_store(
    inner: MemoryBudgetEstimateStore,
    ttl: int,
    clock: Clock,
) -> BudgetEstimateStore:
    return CachedBudgetEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetEstimateQuery:
    """Selects budget estimates. Empty fields match all."""

    region: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetEstimate) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetEstimate]) -> list[BudgetEstimate]:
        matched: list[BudgetEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_estimates(store: BudgetEstimateStore, query: BudgetEstimateQuery) -> list[BudgetEstimate]:
    return query.apply(store.list())


class BudgetEstimateStep(Protocol):
    """One step of the budget estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetEstimate, value: float) -> float: ...


@dataclass
class CapBudgetEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BudgetEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionBudgetEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: BudgetEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedBudgetEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BudgetEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBudgetEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BudgetEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BudgetEstimateEngine:
    """Runs the budget estimate steps in order and keeps a trace of each."""

    steps: list[BudgetEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BudgetEstimate) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BudgetEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_budget_estimate_engine(flags: Registry) -> BudgetEstimateEngine:
    return BudgetEstimateEngine(
        steps=[CapBudgetEstimateAdjuster(cap=21737.0), RegionBudgetEstimateAdjuster(factors={"south": 0.96, "central": 1.4}), FlaggedBudgetEstimateAdjuster(flags=flags, flag="budget-estimate-default", percent=1.1), TieredBudgetEstimateAdjuster(bounds=[5032.0, 5081.0], rates=[0.88, 1.19])],
        trace=[],
        floor=1.6,
        ceiling=18548.6,
    )


@dataclass
class BudgetEstimateView:
    """How screens and exports show a budget estimate."""

    code: str
    label_text: str
    retries: str
    score: str
    archived: str
    summary_text: str
    region: str
    category_text: str
    maximum: str
    status_label: str


def to_budget_estimate_view(item: BudgetEstimate) -> BudgetEstimateView:
    return BudgetEstimateView(
        code=item.code,
        label_text=truncate(item.label, 40),
        retries=str(item.retries),
        score=format(item.score, ".2f"),
        archived=f"{item.archived}",
        summary_text=item.summary,
        region=truncate(item.region, 120),
        category_text=truncate(item.category, 80),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_budget_estimate_views(items: list[BudgetEstimate]) -> list[BudgetEstimateView]:
    views: list[BudgetEstimateView] = []
    for item in items:
        views.append(to_budget_estimate_view(item))
    return views


def sum_budget_estimate_view(view: BudgetEstimateView) -> float:
    parsed_retries = int(view.retries)
    parsed_score = float(view.score)
    parsed_maximum = float(view.maximum)
    return float(parsed_retries) + parsed_score + parsed_maximum


def merge_budget_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def budget_estimate_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
