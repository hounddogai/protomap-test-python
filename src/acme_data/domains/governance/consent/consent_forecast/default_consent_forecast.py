"""Default consent forecasts: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultConsentForecastStatus(StrEnum):
    """Where a default consent forecast is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultConsentForecast:
    """A default consent forecast. Its code is unique within a tenant."""

    code: str
    name: str
    drift: float
    priority: int
    maximum: float
    cost: float
    status: DefaultConsentForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultConsentForecastStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultConsentForecastStatus) -> bool:
        match self.status:
            case DefaultConsentForecastStatus.PROPOSED:
                return next_ == DefaultConsentForecastStatus.REJECTED
            case DefaultConsentForecastStatus.APPROVED:
                match next_:
                    case DefaultConsentForecastStatus.REJECTED | DefaultConsentForecastStatus.WITHDRAWN:
                        return True
                return False
            case DefaultConsentForecastStatus.REJECTED:
                match next_:
                    case DefaultConsentForecastStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultConsentForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default consent forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default consent forecast'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.maximum - float(self.priority), 2)

    def copy(self) -> DefaultConsentForecast:
        return DefaultConsentForecast(
            code=self.code,
            name=self.name,
            drift=self.drift,
            priority=self.priority,
            maximum=self.maximum,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_consent_forecast(code: str, name: str) -> DefaultConsentForecast:
    """Starts a default consent forecast in status proposed."""
    return DefaultConsentForecast(
        code=code,
        name=name,
        drift=0.0,
        priority=0,
        maximum=0.0,
        cost=0.0,
        status=DefaultConsentForecastStatus.PROPOSED,
    )


class DefaultConsentForecastRule(Protocol):
    """A rule a default consent forecast must pass. Check returns its problems, or none."""

    def check(self, item: DefaultConsentForecast) -> list[str]: ...


@dataclass
class DefaultConsentForecastAllowedNameRule:
    allowed: list[str]

    def check(self, item: DefaultConsentForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is expired"]
        return []


@dataclass
class DefaultConsentForecastCodePrefixRule:
    prefix: str

    def check(self, item: DefaultConsentForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultConsentForecastCostRangeRule:
    min: float
    max: float

    def check(self, item: DefaultConsentForecast) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultConsentForecastValidator:
    """Runs every rule of a default consent forecast."""

    rules: list[DefaultConsentForecastRule]

    def validate(self, item: DefaultConsentForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultConsentForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultConsentForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_consent_forecast_validator() -> DefaultConsentForecastValidator:
    return DefaultConsentForecastValidator(
        rules=[DefaultConsentForecastAllowedNameRule(allowed=[]), DefaultConsentForecastCodePrefixRule(prefix="REF"), DefaultConsentForecastCostRangeRule(min=6.5, max=3907.0)],
    )


class DefaultConsentForecastStore(Protocol):
    """Keeps default consent forecasts by code."""

    def find(self, code: str) -> DefaultConsentForecast | None: ...

    def save(self, item: DefaultConsentForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultConsentForecast]: ...


@dataclass
class MemoryDefaultConsentForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultConsentForecast]
    order: list[str]

    def find(self, code: str) -> DefaultConsentForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultConsentForecast) -> None:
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

    def list(self) -> list[DefaultConsentForecast]:
        out: list[DefaultConsentForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_consent_forecast_store() -> DefaultConsentForecastStore:
    return MemoryDefaultConsentForecastStore(items={}, order=[])


@dataclass
class CachedDefaultConsentForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultConsentForecastStore
    entries: dict[str, DefaultConsentForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultConsentForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultConsentForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultConsentForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultConsentForecast]:
        return self.inner.list()


def new_cached_default_consent_forecast_store(
    inner: MemoryDefaultConsentForecastStore,
    ttl: int,
    clock: Clock,
) -> DefaultConsentForecastStore:
    return CachedDefaultConsentForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultConsentForecastQuery:
    """Selects default consent forecasts. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultConsentForecast) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultConsentForecast]) -> list[DefaultConsentForecast]:
        matched: list[DefaultConsentForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_consent_forecasts(
    store: DefaultConsentForecastStore,
    query: DefaultConsentForecastQuery,
) -> list[DefaultConsentForecast]:
    return query.apply(store.list())


class DefaultConsentForecastStep(Protocol):
    """One step of the default consent forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultConsentForecast, value: float) -> float: ...


@dataclass
class PercentDefaultConsentForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultConsentForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedDefaultConsentForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultConsentForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultConsentForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultConsentForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumDefaultConsentForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultConsentForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultConsentForecastEngine:
    """Runs the default consent forecast steps in order and keeps a trace of each."""

    steps: list[DefaultConsentForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultConsentForecast) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[DefaultConsentForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_consent_forecast_engine(flags: Registry) -> DefaultConsentForecastEngine:
    return DefaultConsentForecastEngine(
        steps=[PercentDefaultConsentForecastAdjuster(percent=-7.2), FlaggedDefaultConsentForecastAdjuster(flags=flags, flag="default-consent-forecast-legacy", percent=7.5), RoundingDefaultConsentForecastAdjuster(step=0.05), MinimumDefaultConsentForecastAdjuster(minimum=17.4)],
        trace=[],
        floor=3.6,
        ceiling=2470.9,
    )


@dataclass
class DefaultConsentForecastView:
    """How screens and exports show a default consent forecast."""

    code_text: str
    name: str
    drift_text: str
    priority: str
    maximum: str
    cost_text: str
    status_label: str


def to_default_consent_forecast_view(item: DefaultConsentForecast) -> DefaultConsentForecastView:
    return DefaultConsentForecastView(
        code_text=truncate(item.code, 120),
        name=truncate(item.name, 80),
        drift_text=format(item.drift, ".2f"),
        priority=str(item.priority),
        maximum=format(item.maximum, ".2f"),
        cost_text=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_consent_forecast_views(items: list[DefaultConsentForecast]) -> list[DefaultConsentForecastView]:
    views: list[DefaultConsentForecastView] = []
    for item in items:
        views.append(to_default_consent_forecast_view(item))
    return views


def sum_default_consent_forecast_view(view: DefaultConsentForecastView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_priority = int(view.priority)
    parsed_maximum = float(view.maximum)
    return parsed_drift + float(parsed_priority) + parsed_maximum


@dataclass
class DefaultConsentForecastReport:
    """Totals of default consent forecasts by name."""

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


def build_default_consent_forecast_report(
    title: str,
    items: list[DefaultConsentForecast],
    clock: Clock,
) -> DefaultConsentForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return DefaultConsentForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultConsentForecastManager:
    """Moves default consent forecasts through their life cycle and keeps a journal of what it did."""

    store: DefaultConsentForecastStore
    validator: DefaultConsentForecastValidator
    clock: Clock
    journal: list[str]
    engine: DefaultConsentForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default consent forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultConsentForecastStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default consent forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultConsentForecastStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default consent forecast {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_default_consent_forecast_manager(
    store: DefaultConsentForecastStore,
    clock: Clock,
    flags: Registry,
) -> DefaultConsentForecastManager:
    return DefaultConsentForecastManager(
        store=store,
        validator=default_default_consent_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_default_consent_forecast_engine(flags),
    )


def merge_default_consent_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_default_consent_forecast_code(code: str) -> str:
    """Puts a default consent forecast code in its canonical DCF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCF-"):
        return clean
    return f"DCF-{clean.replace(' ', '-')}"
