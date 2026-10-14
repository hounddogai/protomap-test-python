"""Parameter estimates: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.ledger.snapshot_ledger import snapshot_ledger_weight
from acme_data.domains.notebooks.snapshot.ledger.snapshot_milestone import SnapshotMilestone
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ParameterEstimateStatus(StrEnum):
    """Where a parameter estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ParameterEstimate:
    """One parameter estimate, with what the planners need to act on it."""

    code: str
    label: str
    locale: str
    visible: bool
    description: str
    floor_value: float
    accuracy: float
    status: ParameterEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ParameterEstimateStatus) -> bool:
        match self.status:
            case ParameterEstimateStatus.OPEN:
                match next_:
                    case ParameterEstimateStatus.ARCHIVED:
                        return True
                return False
            case ParameterEstimateStatus.IN_REVIEW:
                match next_:
                    case ParameterEstimateStatus.RESOLVED | ParameterEstimateStatus.REOPENED:
                        return True
                return False
            case ParameterEstimateStatus.RESOLVED:
                match next_:
                    case ParameterEstimateStatus.REOPENED:
                        return True
                return False
            case ParameterEstimateStatus.REOPENED:
                match next_:
                    case ParameterEstimateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ParameterEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_volume(self) -> float:
        return round(self.accuracy - self.floor_value, 2)

    def copy(self) -> ParameterEstimate:
        return ParameterEstimate(
            code=self.code,
            label=self.label,
            locale=self.locale,
            visible=self.visible,
            description=self.description,
            floor_value=self.floor_value,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_parameter_estimate(code: str, label: str) -> ParameterEstimate:
    """Starts a parameter estimate in status open."""
    return ParameterEstimate(
        code=code,
        label=label,
        locale="",
        visible=False,
        description="",
        floor_value=0.0,
        accuracy=0.0,
        status=ParameterEstimateStatus.OPEN,
    )


class ParameterEstimateRule(Protocol):
    """A rule a parameter estimate must pass. Check returns its problems, or none."""

    def check(self, item: ParameterEstimate) -> list[str]: ...


@dataclass
class ParameterEstimateRequiredLabelRule:
    message: str

    def check(self, item: ParameterEstimate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterEstimateDescriptionLengthRule:
    max_length: int

    def check(self, item: ParameterEstimate) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterEstimateFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: ParameterEstimate) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class ParameterEstimateLabelLengthRule:
    max_length: int

    def check(self, item: ParameterEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterEstimateRequiredCodeRule:
    message: str

    def check(self, item: ParameterEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterEstimateCodeLengthRule:
    max_length: int

    def check(self, item: ParameterEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterEstimateValidator:
    """Runs every rule of a parameter estimate."""

    rules: list[ParameterEstimateRule]

    def validate(self, item: ParameterEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ParameterEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_estimate_validator() -> ParameterEstimateValidator:
    return ParameterEstimateValidator(
        rules=[ParameterEstimateRequiredLabelRule(message="parameter estimate needs a value"), ParameterEstimateDescriptionLengthRule(max_length=3600), ParameterEstimateFloorValueRangeRule(min=9.3, max=3630.8), ParameterEstimateLabelLengthRule(max_length=86400), ParameterEstimateRequiredCodeRule(message="parameter estimate needs a value"), ParameterEstimateCodeLengthRule(max_length=3600)],
    )


class ParameterEstimateStore(Protocol):
    """Keeps parameter estimates by code."""

    def find(self, code: str) -> ParameterEstimate | None: ...

    def save(self, item: ParameterEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterEstimate]: ...


@dataclass
class MemoryParameterEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterEstimate]
    order: list[str]

    def find(self, code: str) -> ParameterEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterEstimate) -> None:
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

    def list(self) -> list[ParameterEstimate]:
        out: list[ParameterEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_estimate_store() -> ParameterEstimateStore:
    return MemoryParameterEstimateStore(items={}, order=[])


@dataclass
class CachedParameterEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterEstimateStore
    entries: dict[str, ParameterEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterEstimate]:
        return self.inner.list()


def new_cached_parameter_estimate_store(
    inner: MemoryParameterEstimateStore,
    ttl: int,
    clock: Clock,
) -> ParameterEstimateStore:
    return CachedParameterEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterEstimateQuery:
    """Selects parameter estimates. Empty fields match all."""

    locale: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterEstimate) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterEstimate]) -> list[ParameterEstimate]:
        matched: list[ParameterEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_estimates(
    store: ParameterEstimateStore,
    query: ParameterEstimateQuery,
) -> list[ParameterEstimate]:
    return query.apply(store.list())


class ParameterEstimateModifier(Protocol):
    """One step of the parameter estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterEstimate, value: float) -> float: ...


@dataclass
class RoundingParameterEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ParameterEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapParameterEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ParameterEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumParameterEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ParameterEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocaleParameterEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ParameterEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentParameterEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ParameterEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredParameterEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ParameterEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ParameterEstimateEngine:
    """Runs the parameter estimate steps in order and keeps a trace of each."""

    steps: list[ParameterEstimateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ParameterEstimate) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[ParameterEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_parameter_estimate_engine() -> ParameterEstimateEngine:
    return ParameterEstimateEngine(
        steps=[RoundingParameterEstimateAdjuster(step=0.1), CapParameterEstimateAdjuster(cap=29222.0), MinimumParameterEstimateAdjuster(minimum=1.4), LocaleParameterEstimateAdjuster(factors={"retail": 1.34}), PercentParameterEstimateAdjuster(percent=-5.1), TieredParameterEstimateAdjuster(bounds=[8483.0, 9117.0], rates=[1.03, 0.97])],
        trace=[],
        floor=0.8,
        ceiling=78620.9,
    )


@dataclass
class ParameterEstimateView:
    """How screens and exports show a parameter estimate."""

    code: str
    label: str
    locale: str
    visible: str
    description: str
    floor_value_text: str
    accuracy_text: str
    status_label: str


def to_parameter_estimate_view(item: ParameterEstimate) -> ParameterEstimateView:
    return ParameterEstimateView(
        code=item.code,
        label=item.label,
        locale=truncate(item.locale, 40),
        visible=f"{item.visible}",
        description=item.description,
        floor_value_text=format(item.floor_value, ".2f"),
        accuracy_text=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_estimate_views(items: list[ParameterEstimate]) -> list[ParameterEstimateView]:
    views: list[ParameterEstimateView] = []
    for item in items:
        views.append(to_parameter_estimate_view(item))
    return views


def sum_parameter_estimate_view(view: ParameterEstimateView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    parsed_accuracy = float(view.accuracy_text)
    return parsed_floor_value + parsed_accuracy


@dataclass
class ParameterEstimateService:
    """Moves parameter estimates through their life cycle and keeps a journal of what it did."""

    store: ParameterEstimateStore
    validator: ParameterEstimateValidator
    clock: Clock
    journal: list[str]
    engine: ParameterEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(ParameterEstimateStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ParameterEstimateStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter estimate {code} not found")
        result = self.engine.run(item)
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


def new_parameter_estimate_service(store: ParameterEstimateStore, clock: Clock) -> ParameterEstimateService:
    return ParameterEstimateService(
        store=store,
        validator=default_parameter_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_parameter_estimate_engine(),
    )


def merge_parameter_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def parameter_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68866.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68866.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_snapshot_milestones_for_estimate(items: list[SnapshotMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_parameter_estimates_from_milestone(items: list[SnapshotMilestone]) -> list[ParameterEstimate]:
    out: list[ParameterEstimate] = []
    for item in items:
        derived = new_parameter_estimate(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_parameter_estimate(item: ParameterEstimate) -> float:
    return snapshot_ledger_weight(9, True)
