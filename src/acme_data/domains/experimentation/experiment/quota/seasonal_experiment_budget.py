"""Seasonal experiment budgets: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class SeasonalExperimentBudgetStatus(StrEnum):
    """Where a seasonal experiment budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalExperimentBudget:
    """A seasonal experiment budget. Its code is unique within a tenant."""

    code: str
    label: str
    checksum: str
    cost: float
    version: int
    model_id: str
    name: str
    ratio: float
    status: SeasonalExperimentBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExperimentBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalExperimentBudgetStatus) -> bool:
        match self.status:
            case SeasonalExperimentBudgetStatus.PROPOSED:
                match next_:
                    case SeasonalExperimentBudgetStatus.REJECTED:
                        return True
                return False
            case SeasonalExperimentBudgetStatus.APPROVED:
                match next_:
                    case SeasonalExperimentBudgetStatus.REJECTED | SeasonalExperimentBudgetStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalExperimentBudgetStatus.REJECTED:
                return next_ == SeasonalExperimentBudgetStatus.WITHDRAWN
        return False

    def move_to(self, next_: SeasonalExperimentBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal experiment budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'seasonal experiment budget'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.version) + self.ratio, 2)

    def copy(self) -> SeasonalExperimentBudget:
        return SeasonalExperimentBudget(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            cost=self.cost,
            version=self.version,
            model_id=self.model_id,
            name=self.name,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_experiment_budget(code: str, label: str) -> SeasonalExperimentBudget:
    """Starts a seasonal experiment budget in status proposed."""
    return SeasonalExperimentBudget(
        code=code,
        label=label,
        checksum="",
        cost=0.0,
        version=0,
        model_id="",
        name="",
        ratio=0.0,
        status=SeasonalExperimentBudgetStatus.PROPOSED,
    )


class SeasonalExperimentBudgetRule(Protocol):
    """A rule a seasonal experiment budget must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExperimentBudget) -> list[str]: ...


@dataclass
class SeasonalExperimentBudgetChecksumLengthRule:
    max_length: int

    def check(self, item: SeasonalExperimentBudget) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExperimentBudgetCostRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalExperimentBudget) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalExperimentBudgetRatioRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalExperimentBudget) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class SeasonalExperimentBudgetRequiredModelIdRule:
    message: str

    def check(self, item: SeasonalExperimentBudget) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExperimentBudgetVersionRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalExperimentBudget) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalExperimentBudgetValidator:
    """Runs every rule of a seasonal experiment budget."""

    rules: list[SeasonalExperimentBudgetRule]

    def validate(self, item: SeasonalExperimentBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalExperimentBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExperimentBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_experiment_budget_validator() -> SeasonalExperimentBudgetValidator:
    return SeasonalExperimentBudgetValidator(
        rules=[SeasonalExperimentBudgetChecksumLengthRule(max_length=16), SeasonalExperimentBudgetCostRangeRule(min=4.4, max=3030.5), SeasonalExperimentBudgetRatioRangeRule(min=7.8, max=1245.6), SeasonalExperimentBudgetRequiredModelIdRule(message="seasonal experiment budget needs this field"), SeasonalExperimentBudgetVersionRangeRule(min=16, max=255)],
    )


class SeasonalExperimentBudgetStore(Protocol):
    """Keeps seasonal experiment budgets by code."""

    def find(self, code: str) -> SeasonalExperimentBudget | None: ...

    def save(self, item: SeasonalExperimentBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalExperimentBudget]: ...


@dataclass
class MemorySeasonalExperimentBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalExperimentBudget]
    order: list[str]

    def find(self, code: str) -> SeasonalExperimentBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalExperimentBudget) -> None:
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

    def list(self) -> list[SeasonalExperimentBudget]:
        out: list[SeasonalExperimentBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_experiment_budget_store() -> SeasonalExperimentBudgetStore:
    return MemorySeasonalExperimentBudgetStore(items={}, order=[])


@dataclass
class CachedSeasonalExperimentBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalExperimentBudgetStore
    entries: dict[str, SeasonalExperimentBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalExperimentBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalExperimentBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalExperimentBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalExperimentBudget]:
        return self.inner.list()


def new_cached_seasonal_experiment_budget_store(
    inner: MemorySeasonalExperimentBudgetStore,
    ttl: int,
    clock: Clock,
) -> SeasonalExperimentBudgetStore:
    return CachedSeasonalExperimentBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalExperimentBudgetQuery:
    """Selects seasonal experiment budgets. Empty fields match all."""

    label: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalExperimentBudget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalExperimentBudget]) -> list[SeasonalExperimentBudget]:
        matched: list[SeasonalExperimentBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_experiment_budgets(
    store: SeasonalExperimentBudgetStore,
    query: SeasonalExperimentBudgetQuery,
) -> list[SeasonalExperimentBudget]:
    return query.apply(store.list())


class SeasonalExperimentBudgetStep(Protocol):
    """One step of the seasonal experiment budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalExperimentBudget, value: float) -> float: ...


@dataclass
class PercentSeasonalExperimentBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalExperimentBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSeasonalExperimentBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalExperimentBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelSeasonalExperimentBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SeasonalExperimentBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedSeasonalExperimentBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalExperimentBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalExperimentBudgetEngine:
    """Runs the seasonal experiment budget steps in order and keeps a trace of each."""

    steps: list[SeasonalExperimentBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalExperimentBudget) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalExperimentBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_experiment_budget_engine(flags: Registry) -> SeasonalExperimentBudgetEngine:
    return SeasonalExperimentBudgetEngine(
        steps=[PercentSeasonalExperimentBudgetAdjuster(percent=-18.9), CapSeasonalExperimentBudgetAdjuster(cap=45808.0), LabelSeasonalExperimentBudgetAdjuster(factors={"east": 1.35}), FlaggedSeasonalExperimentBudgetAdjuster(flags=flags, flag="seasonal-experiment-budget-scheduled", percent=4.4)],
        trace=[],
        floor=1.8,
        ceiling=37400.9,
    )


@dataclass
class SeasonalExperimentBudgetView:
    """How screens and exports show a seasonal experiment budget."""

    code_text: str
    label: str
    checksum_text: str
    cost: str
    version: str
    model_id: str
    name: str
    ratio: str
    status_label: str


def to_seasonal_experiment_budget_view(item: SeasonalExperimentBudget) -> SeasonalExperimentBudgetView:
    return SeasonalExperimentBudgetView(
        code_text=item.code,
        label=truncate(item.label, 80),
        checksum_text=item.checksum,
        cost=format(item.cost, ".2f"),
        version=str(item.version),
        model_id=item.model_id,
        name=item.name,
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_experiment_budget_views(
    items: list[SeasonalExperimentBudget],
) -> list[SeasonalExperimentBudgetView]:
    views: list[SeasonalExperimentBudgetView] = []
    for item in items:
        views.append(to_seasonal_experiment_budget_view(item))
    return views


def sum_seasonal_experiment_budget_view(view: SeasonalExperimentBudgetView) -> float:
    parsed_cost = float(view.cost)
    parsed_version = int(view.version)
    parsed_ratio = float(view.ratio)
    return parsed_cost + float(parsed_version) + parsed_ratio


@dataclass
class SeasonalExperimentBudgetDesk:
    """Moves seasonal experiment budgets through their life cycle and keeps a journal of what it did."""

    store: SeasonalExperimentBudgetStore
    validator: SeasonalExperimentBudgetValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalExperimentBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal experiment budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalExperimentBudgetStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal experiment budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalExperimentBudgetStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal experiment budget {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_seasonal_experiment_budget_desk(
    store: SeasonalExperimentBudgetStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalExperimentBudgetDesk:
    return SeasonalExperimentBudgetDesk(
        store=store,
        validator=default_seasonal_experiment_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_experiment_budget_engine(flags),
    )


def seasonal_experiment_budget_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_seasonal_experiment_budget_code(code: str) -> str:
    """Puts a seasonal experiment budget code in its canonical SEB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SEB-"):
        return clean
    return f"SEB-{clean.replace(' ', '-')}"


def seasonal_experiment_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37526.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37526.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_seasonal_experiment_budget(score: float) -> str:
    """Names the band a seasonal experiment budget score falls in."""
    if score < 16.6:
        return "watch"
    if score < 36.7:
        return "high"
    if score < 58.7:
        return "low"
    if score < 61.4:
        return "critical"
    return "medium"
