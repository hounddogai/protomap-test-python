"""Default rule set forecasts: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.incident_exception.incident_group import (
    IncidentGroup,
    incident_group_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultRuleSetForecastStatus(StrEnum):
    """Where a default rule set forecast is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultRuleSetForecast:
    """A default rule set forecast. Its code is unique within a tenant."""

    code: str
    name: str
    dataset_id: str
    window_days: int
    budget: float
    capacity: int
    archived: bool
    category: str
    active: bool
    bytes_scanned: int
    status: DefaultRuleSetForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultRuleSetForecastStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultRuleSetForecastStatus) -> bool:
        match self.status:
            case DefaultRuleSetForecastStatus.NEW:
                match next_:
                    case DefaultRuleSetForecastStatus.FAILED:
                        return True
                return False
            case DefaultRuleSetForecastStatus.QUEUED:
                match next_:
                    case DefaultRuleSetForecastStatus.RUNNING:
                        return True
                return False
            case DefaultRuleSetForecastStatus.RUNNING:
                match next_:
                    case DefaultRuleSetForecastStatus.DONE:
                        return True
                return False
            case DefaultRuleSetForecastStatus.DONE:
                return next_ == DefaultRuleSetForecastStatus.FAILED
        return False

    def move_to(self, next_: DefaultRuleSetForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default rule set forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_exposure(self) -> float:
        return round(self.budget * float(self.bytes_scanned), 2)

    def copy(self) -> DefaultRuleSetForecast:
        return DefaultRuleSetForecast(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            window_days=self.window_days,
            budget=self.budget,
            capacity=self.capacity,
            archived=self.archived,
            category=self.category,
            active=self.active,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_default_rule_set_forecast(code: str, name: str) -> DefaultRuleSetForecast:
    """Starts a default rule set forecast in status new."""
    return DefaultRuleSetForecast(
        code=code,
        name=name,
        dataset_id="",
        window_days=0,
        budget=0.0,
        capacity=0,
        archived=False,
        category="",
        active=False,
        bytes_scanned=0,
        status=DefaultRuleSetForecastStatus.NEW,
    )


class DefaultRuleSetForecastRule(Protocol):
    """A rule a default rule set forecast must pass. Check returns its problems, or none."""

    def check(self, item: DefaultRuleSetForecast) -> list[str]: ...


@dataclass
class DefaultRuleSetForecastCategoryLengthRule:
    max_length: int

    def check(self, item: DefaultRuleSetForecast) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultRuleSetForecastBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: DefaultRuleSetForecast) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class DefaultRuleSetForecastNameLengthRule:
    max_length: int

    def check(self, item: DefaultRuleSetForecast) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultRuleSetForecastRequiredCategoryRule:
    message: str

    def check(self, item: DefaultRuleSetForecast) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultRuleSetForecastCodePrefixRule:
    prefix: str

    def check(self, item: DefaultRuleSetForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultRuleSetForecastValidator:
    """Runs every rule of a default rule set forecast."""

    rules: list[DefaultRuleSetForecastRule]

    def validate(self, item: DefaultRuleSetForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultRuleSetForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultRuleSetForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_rule_set_forecast_validator() -> DefaultRuleSetForecastValidator:
    return DefaultRuleSetForecastValidator(
        rules=[DefaultRuleSetForecastCategoryLengthRule(max_length=32), DefaultRuleSetForecastBytesScannedRangeRule(min=80, max=255), DefaultRuleSetForecastNameLengthRule(max_length=3600), DefaultRuleSetForecastRequiredCategoryRule(message="default rule set forecast needs a value"), DefaultRuleSetForecastCodePrefixRule(prefix="Q")],
    )


class DefaultRuleSetForecastStore(Protocol):
    """Keeps default rule set forecasts by code."""

    def find(self, code: str) -> DefaultRuleSetForecast | None: ...

    def save(self, item: DefaultRuleSetForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultRuleSetForecast]: ...


@dataclass
class MemoryDefaultRuleSetForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultRuleSetForecast]
    order: list[str]

    def find(self, code: str) -> DefaultRuleSetForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultRuleSetForecast) -> None:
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

    def list(self) -> list[DefaultRuleSetForecast]:
        out: list[DefaultRuleSetForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_rule_set_forecast_store() -> DefaultRuleSetForecastStore:
    return MemoryDefaultRuleSetForecastStore(items={}, order=[])


@dataclass
class CachedDefaultRuleSetForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultRuleSetForecastStore
    entries: dict[str, DefaultRuleSetForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultRuleSetForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultRuleSetForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultRuleSetForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultRuleSetForecast]:
        return self.inner.list()


def new_cached_default_rule_set_forecast_store(
    inner: MemoryDefaultRuleSetForecastStore,
    ttl: int,
    clock: Clock,
) -> DefaultRuleSetForecastStore:
    return CachedDefaultRuleSetForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultRuleSetForecastQuery:
    """Selects default rule set forecasts. Empty fields match all."""

    category: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultRuleSetForecast) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultRuleSetForecast]) -> list[DefaultRuleSetForecast]:
        matched: list[DefaultRuleSetForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_rule_set_forecasts(
    store: DefaultRuleSetForecastStore,
    query: DefaultRuleSetForecastQuery,
) -> list[DefaultRuleSetForecast]:
    return query.apply(store.list())


class DefaultRuleSetForecastAdjuster(Protocol):
    """One step of the default rule set forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultRuleSetForecast, value: float) -> float: ...


@dataclass
class CategoryDefaultRuleSetForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: DefaultRuleSetForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDefaultRuleSetForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultRuleSetForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultRuleSetForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultRuleSetForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumDefaultRuleSetForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultRuleSetForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDefaultRuleSetForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultRuleSetForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedDefaultRuleSetForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultRuleSetForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultRuleSetForecastEngine:
    """Runs the default rule set forecast steps in order and keeps a trace of each."""

    steps: list[DefaultRuleSetForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultRuleSetForecast) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultRuleSetForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_rule_set_forecast_engine(flags: Registry) -> DefaultRuleSetForecastEngine:
    return DefaultRuleSetForecastEngine(
        steps=[CategoryDefaultRuleSetForecastAdjuster(factors={"south": 0.79}), PercentDefaultRuleSetForecastAdjuster(percent=-18.8), RoundingDefaultRuleSetForecastAdjuster(step=0.5), MinimumDefaultRuleSetForecastAdjuster(minimum=26.6), CapDefaultRuleSetForecastAdjuster(cap=14191.0), FlaggedDefaultRuleSetForecastAdjuster(flags=flags, flag="default-rule-set-forecast-pending", percent=-9.9)],
        trace=[],
        floor=1.5,
        ceiling=98851.4,
    )


@dataclass
class DefaultRuleSetForecastView:
    """How screens and exports show a default rule set forecast."""

    code: str
    name_text: str
    dataset_id_text: str
    window_days: str
    budget: str
    capacity: str
    archived: str
    category_text: str
    active: str
    bytes_scanned: str
    status_label: str


def to_default_rule_set_forecast_view(item: DefaultRuleSetForecast) -> DefaultRuleSetForecastView:
    return DefaultRuleSetForecastView(
        code=truncate(item.code, 120),
        name_text=item.name,
        dataset_id_text=item.dataset_id,
        window_days=str(item.window_days),
        budget=format(item.budget, ".2f"),
        capacity=str(item.capacity),
        archived=f"{item.archived}",
        category_text=item.category,
        active=f"{item.active}",
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_default_rule_set_forecast_views(items: list[DefaultRuleSetForecast]) -> list[DefaultRuleSetForecastView]:
    views: list[DefaultRuleSetForecastView] = []
    for item in items:
        views.append(to_default_rule_set_forecast_view(item))
    return views


def sum_default_rule_set_forecast_view(view: DefaultRuleSetForecastView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_budget = float(view.budget)
    parsed_capacity = int(view.capacity)
    return float(parsed_window_days) + parsed_budget + float(parsed_capacity)


@dataclass
class DefaultRuleSetForecastCoordinator:
    """Moves default rule set forecasts through their life cycle and keeps a journal of what it did."""

    store: DefaultRuleSetForecastStore
    validator: DefaultRuleSetForecastValidator
    clock: Clock
    journal: list[str]
    engine: DefaultRuleSetForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default rule set forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultRuleSetForecastStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default rule set forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultRuleSetForecastStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default rule set forecast {code} not found")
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


def new_default_rule_set_forecast_coordinator(
    store: DefaultRuleSetForecastStore,
    clock: Clock,
    flags: Registry,
) -> DefaultRuleSetForecastCoordinator:
    return DefaultRuleSetForecastCoordinator(
        store=store,
        validator=default_default_rule_set_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_default_rule_set_forecast_engine(flags),
    )


def probe_default_rule_set_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-rule-set-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_default_rule_set_forecast_code(code: str) -> str:
    """Puts a default rule set forecast code in its canonical DRSF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DRSF-"):
        return clean
    return f"DRSF-{clean.replace(' ', '-')}"


def default_rule_set_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def default_rule_set_forecast_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_incident_groups_for_forecast(items: list[IncidentGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_default_rule_set_forecasts_from_group(items: list[IncidentGroup]) -> list[DefaultRuleSetForecast]:
    out: list[DefaultRuleSetForecast] = []
    for item in items:
        derived = new_default_rule_set_forecast(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_default_rule_set_forecast(item: DefaultRuleSetForecast) -> float:
    return incident_group_weight(3, True)
