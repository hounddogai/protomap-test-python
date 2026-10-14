"""Deployment forecasts: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeploymentForecastStatus(StrEnum):
    """Where a deployment forecast is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DeploymentForecast:
    """A deployment forecast as the deployment team keeps it."""

    code: str
    title: str
    phone: str
    currency: str
    expires_at: int
    attributes: dict[str, str]
    label: str
    limit: int
    maximum: float
    unit: str
    summary: str
    status: DeploymentForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentForecastStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DeploymentForecastStatus) -> bool:
        match self.status:
            case DeploymentForecastStatus.PROPOSED:
                match next_:
                    case DeploymentForecastStatus.REJECTED | DeploymentForecastStatus.WITHDRAWN:
                        return True
                return False
            case DeploymentForecastStatus.APPROVED:
                return next_ == DeploymentForecastStatus.REJECTED
            case DeploymentForecastStatus.REJECTED:
                return next_ == DeploymentForecastStatus.WITHDRAWN
        return False

    def move_to(self, next_: DeploymentForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(self.maximum - float(self.limit), 2)

    def copy(self) -> DeploymentForecast:
        return DeploymentForecast(
            code=self.code,
            title=self.title,
            phone=self.phone,
            currency=self.currency,
            expires_at=self.expires_at,
            attributes=self.attributes,
            label=self.label,
            limit=self.limit,
            maximum=self.maximum,
            unit=self.unit,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_deployment_forecast(code: str, title: str) -> DeploymentForecast:
    """Starts a deployment forecast in status proposed."""
    return DeploymentForecast(
        code=code,
        title=title,
        phone="",
        currency="",
        expires_at=0,
        attributes={},
        label="",
        limit=0,
        maximum=0.0,
        unit="",
        summary="",
        status=DeploymentForecastStatus.PROPOSED,
    )


class DeploymentForecastRule(Protocol):
    """A rule a deployment forecast must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentForecast) -> list[str]: ...


@dataclass
class DeploymentForecastTitleLengthRule:
    max_length: int

    def check(self, item: DeploymentForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentForecastExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: DeploymentForecast) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeploymentForecastRequiredTitleRule:
    message: str

    def check(self, item: DeploymentForecast) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentForecastValidator:
    """Runs every rule of a deployment forecast."""

    rules: list[DeploymentForecastRule]

    def validate(self, item: DeploymentForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeploymentForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_forecast_validator() -> DeploymentForecastValidator:
    return DeploymentForecastValidator(
        rules=[DeploymentForecastTitleLengthRule(max_length=1000), DeploymentForecastExpiresAtRangeRule(min=16, max=255), DeploymentForecastRequiredTitleRule(message="deployment forecast needs a value")],
    )


class DeploymentForecastStore(Protocol):
    """Keeps deployment forecasts by code."""

    def find(self, code: str) -> DeploymentForecast | None: ...

    def save(self, item: DeploymentForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentForecast]: ...


@dataclass
class MemoryDeploymentForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentForecast]
    order: list[str]

    def find(self, code: str) -> DeploymentForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentForecast) -> None:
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

    def list(self) -> list[DeploymentForecast]:
        out: list[DeploymentForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_forecast_store() -> DeploymentForecastStore:
    return MemoryDeploymentForecastStore(items={}, order=[])


@dataclass
class CachedDeploymentForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentForecastStore
    entries: dict[str, DeploymentForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentForecast]:
        return self.inner.list()


def new_cached_deployment_forecast_store(
    inner: MemoryDeploymentForecastStore,
    ttl: int,
    clock: Clock,
) -> DeploymentForecastStore:
    return CachedDeploymentForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeploymentForecastQuery:
    """Selects deployment forecasts. Empty fields match all."""

    unit: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentForecast) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentForecast]) -> list[DeploymentForecast]:
        matched: list[DeploymentForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_forecasts(
    store: DeploymentForecastStore,
    query: DeploymentForecastQuery,
) -> list[DeploymentForecast]:
    return query.apply(store.list())


class DeploymentForecastFactor(Protocol):
    """One step of the deployment forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentForecast, value: float) -> float: ...


@dataclass
class TieredDeploymentForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeploymentForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDeploymentForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class UnitDeploymentForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: DeploymentForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedDeploymentForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeploymentForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDeploymentForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeploymentForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DeploymentForecastEngine:
    """Runs the deployment forecast steps in order and keeps a trace of each."""

    steps: list[DeploymentForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DeploymentForecast) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeploymentForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_deployment_forecast_engine(flags: Registry) -> DeploymentForecastEngine:
    return DeploymentForecastEngine(
        steps=[TieredDeploymentForecastAdjuster(bounds=[357.0, 1032.0, 7781.0, 8914.0], rates=[0.96, 1.11, 0.94, 0.81]), CapDeploymentForecastAdjuster(cap=6722.0), UnitDeploymentForecastAdjuster(factors={"north": 1.27, "central": 1.04}), FlaggedDeploymentForecastAdjuster(flags=flags, flag="deployment-forecast-strict", percent=3.7), MinimumDeploymentForecastAdjuster(minimum=42.2)],
        trace=[],
        floor=4.9,
        ceiling=37011.8,
    )


@dataclass
class DeploymentForecastView:
    """How screens and exports show a deployment forecast."""

    code: str
    title: str
    phone: str
    currency_text: str
    expires_at_text: str
    label_text: str
    limit: str
    maximum_text: str
    unit: str
    summary: str
    status_label: str


def to_deployment_forecast_view(item: DeploymentForecast) -> DeploymentForecastView:
    return DeploymentForecastView(
        code=item.code,
        title=item.title,
        phone=item.phone,
        currency_text=truncate(item.currency, 120),
        expires_at_text=str(item.expires_at),
        label_text=item.label,
        limit=str(item.limit),
        maximum_text=format(item.maximum, ".2f"),
        unit=item.unit,
        summary=truncate(item.summary, 40),
        status_label=f"{item.status}".upper(),
    )


def to_deployment_forecast_views(items: list[DeploymentForecast]) -> list[DeploymentForecastView]:
    views: list[DeploymentForecastView] = []
    for item in items:
        views.append(to_deployment_forecast_view(item))
    return views


def sum_deployment_forecast_view(view: DeploymentForecastView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_limit = int(view.limit)
    parsed_maximum = float(view.maximum_text)
    return float(parsed_expires_at) + float(parsed_limit) + parsed_maximum


@dataclass
class DeploymentForecastReport:
    """Totals of deployment forecasts by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_deployment_forecast_report(
    title: str,
    items: list[DeploymentForecast],
    clock: Clock,
) -> DeploymentForecastReport:
    groups: dict[str, list[DeploymentForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeploymentForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return DeploymentForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DeploymentForecastService:
    """Moves deployment forecasts through their life cycle and keeps a journal of what it did."""

    store: DeploymentForecastStore
    validator: DeploymentForecastValidator
    clock: Clock
    journal: list[str]
    engine: DeploymentForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentForecastStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentForecastStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment forecast {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_deployment_forecast_service(
    store: DeploymentForecastStore,
    clock: Clock,
    flags: Registry,
) -> DeploymentForecastService:
    return DeploymentForecastService(
        store=store,
        validator=default_deployment_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_deployment_forecast_engine(flags),
    )


def normalize_deployment_forecast_code(code: str) -> str:
    """Puts a deployment forecast code in its canonical DF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DF-"):
        return clean
    return f"DF-{clean.replace(' ', '-')}"


def deployment_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_deployment_forecast(score: float) -> str:
    """Names the band a deployment forecast score falls in."""
    if score < 11.0:
        return "minimal"
    if score < 21.6:
        return "high"
    if score < 50.3:
        return "elevated"
    return "critical"
