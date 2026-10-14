"""Regional consent forecasts: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.segment.audit_record import AuditRecord, classify_audit_record
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalConsentForecastStatus(StrEnum):
    """Where a regional consent forecast is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalConsentForecast:
    """A regional consent forecast. Its code is unique within a tenant."""

    code: str
    title: str
    freshness_hours: int
    window_days: int
    description: str
    score: float
    notes: str
    unit: str
    cost: float
    rate: float
    label: str
    status: RegionalConsentForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalConsentForecastStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalConsentForecastStatus) -> bool:
        match self.status:
            case RegionalConsentForecastStatus.NEW:
                match next_:
                    case RegionalConsentForecastStatus.RUNNING:
                        return True
                return False
            case RegionalConsentForecastStatus.QUEUED:
                match next_:
                    case RegionalConsentForecastStatus.FAILED:
                        return True
                return False
            case RegionalConsentForecastStatus.RUNNING:
                return next_ == RegionalConsentForecastStatus.DONE or next_ == RegionalConsentForecastStatus.FAILED
            case RegionalConsentForecastStatus.DONE:
                return next_ == RegionalConsentForecastStatus.FAILED
        return False

    def move_to(self, next_: RegionalConsentForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional consent forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_volume(self) -> float:
        return round(self.rate - self.cost, 2)

    def copy(self) -> RegionalConsentForecast:
        return RegionalConsentForecast(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            window_days=self.window_days,
            description=self.description,
            score=self.score,
            notes=self.notes,
            unit=self.unit,
            cost=self.cost,
            rate=self.rate,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_regional_consent_forecast(code: str, title: str) -> RegionalConsentForecast:
    """Starts a regional consent forecast in status new."""
    return RegionalConsentForecast(
        code=code,
        title=title,
        freshness_hours=0,
        window_days=0,
        description="",
        score=0.0,
        notes="",
        unit="",
        cost=0.0,
        rate=0.0,
        label="",
        status=RegionalConsentForecastStatus.NEW,
    )


class RegionalConsentForecastRule(Protocol):
    """A rule a regional consent forecast must pass. Check returns its problems, or none."""

    def check(self, item: RegionalConsentForecast) -> list[str]: ...


@dataclass
class RegionalConsentForecastCodeLengthRule:
    max_length: int

    def check(self, item: RegionalConsentForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalConsentForecastRequiredCodeRule:
    message: str

    def check(self, item: RegionalConsentForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalConsentForecastCostRangeRule:
    min: float
    max: float

    def check(self, item: RegionalConsentForecast) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class RegionalConsentForecastValidator:
    """Runs every rule of a regional consent forecast."""

    rules: list[RegionalConsentForecastRule]

    def validate(self, item: RegionalConsentForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalConsentForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalConsentForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_consent_forecast_validator() -> RegionalConsentForecastValidator:
    return RegionalConsentForecastValidator(
        rules=[RegionalConsentForecastCodeLengthRule(max_length=3600), RegionalConsentForecastRequiredCodeRule(message="regional consent forecast needs a value"), RegionalConsentForecastCostRangeRule(min=9.3, max=3758.8)],
    )


class RegionalConsentForecastStore(Protocol):
    """Keeps regional consent forecasts by code."""

    def find(self, code: str) -> RegionalConsentForecast | None: ...

    def save(self, item: RegionalConsentForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalConsentForecast]: ...


@dataclass
class MemoryRegionalConsentForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalConsentForecast]
    order: list[str]

    def find(self, code: str) -> RegionalConsentForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalConsentForecast) -> None:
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

    def list(self) -> list[RegionalConsentForecast]:
        out: list[RegionalConsentForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_consent_forecast_store() -> RegionalConsentForecastStore:
    return MemoryRegionalConsentForecastStore(items={}, order=[])


@dataclass
class CachedRegionalConsentForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalConsentForecastStore
    entries: dict[str, RegionalConsentForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalConsentForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalConsentForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalConsentForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalConsentForecast]:
        return self.inner.list()


def new_cached_regional_consent_forecast_store(
    inner: MemoryRegionalConsentForecastStore,
    ttl: int,
    clock: Clock,
) -> RegionalConsentForecastStore:
    return CachedRegionalConsentForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalConsentForecastQuery:
    """Selects regional consent forecasts. Empty fields match all."""

    unit: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalConsentForecast) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalConsentForecast]) -> list[RegionalConsentForecast]:
        matched: list[RegionalConsentForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_consent_forecasts(
    store: RegionalConsentForecastStore,
    query: RegionalConsentForecastQuery,
) -> list[RegionalConsentForecast]:
    return query.apply(store.list())


class RegionalConsentForecastFactor(Protocol):
    """One step of the regional consent forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalConsentForecast, value: float) -> float: ...


@dataclass
class RegionalConsentForecastCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: RegionalConsentForecast, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class FlaggedRegionalConsentForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalConsentForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalConsentForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalConsentForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRegionalConsentForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalConsentForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class UnitRegionalConsentForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: RegionalConsentForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumRegionalConsentForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalConsentForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalConsentForecastEngine:
    """Runs the regional consent forecast steps in order and keeps a trace of each."""

    steps: list[RegionalConsentForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalConsentForecast) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalConsentForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_consent_forecast_engine(flags: Registry) -> RegionalConsentForecastEngine:
    return RegionalConsentForecastEngine(
        steps=[RegionalConsentForecastCostOffsetAdjuster(weight=1.77), FlaggedRegionalConsentForecastAdjuster(flags=flags, flag="regional-consent-forecast-scheduled", percent=-7.2), RoundingRegionalConsentForecastAdjuster(step=0.1), TieredRegionalConsentForecastAdjuster(bounds=[1193.0, 2644.0, 4994.0, 6199.0], rates=[1.07, 0.91, 0.95, 1.11]), UnitRegionalConsentForecastAdjuster(factors={"west": 0.91, "south": 0.84, "central": 0.84}), MinimumRegionalConsentForecastAdjuster(minimum=44.0)],
        trace=[],
        floor=4.5,
        ceiling=62018.1,
    )


@dataclass
class RegionalConsentForecastView:
    """How screens and exports show a regional consent forecast."""

    code: str
    title: str
    freshness_hours: str
    window_days_text: str
    description: str
    score_text: str
    notes: str
    unit_text: str
    cost: str
    rate: str
    label_text: str
    status_label: str


def to_regional_consent_forecast_view(item: RegionalConsentForecast) -> RegionalConsentForecastView:
    return RegionalConsentForecastView(
        code=truncate(item.code, 64),
        title=truncate(item.title, 64),
        freshness_hours=str(item.freshness_hours),
        window_days_text=str(item.window_days),
        description=item.description,
        score_text=format(item.score, ".2f"),
        notes=truncate(item.notes, 80),
        unit_text=item.unit,
        cost=format(item.cost, ".2f"),
        rate=format(item.rate, ".2f"),
        label_text=truncate(item.label, 64),
        status_label=f"{item.status}".upper(),
    )


def to_regional_consent_forecast_views(items: list[RegionalConsentForecast]) -> list[RegionalConsentForecastView]:
    views: list[RegionalConsentForecastView] = []
    for item in items:
        views.append(to_regional_consent_forecast_view(item))
    return views


def sum_regional_consent_forecast_view(view: RegionalConsentForecastView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_window_days = int(view.window_days_text)
    parsed_score = float(view.score_text)
    return float(parsed_freshness_hours) + float(parsed_window_days) + parsed_score


@dataclass
class RegionalConsentForecastReport:
    """Totals of regional consent forecasts by unit."""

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


def build_regional_consent_forecast_report(
    title: str,
    items: list[RegionalConsentForecast],
    clock: Clock,
) -> RegionalConsentForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return RegionalConsentForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalConsentForecastDesk:
    """Moves regional consent forecasts through their life cycle and keeps a journal of what it did."""

    store: RegionalConsentForecastStore
    validator: RegionalConsentForecastValidator
    clock: Clock
    journal: list[str]
    engine: RegionalConsentForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional consent forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalConsentForecastStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional consent forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalConsentForecastStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional consent forecast {code} not found")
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


def new_regional_consent_forecast_desk(
    store: RegionalConsentForecastStore,
    clock: Clock,
    flags: Registry,
) -> RegionalConsentForecastDesk:
    return RegionalConsentForecastDesk(
        store=store,
        validator=default_regional_consent_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_consent_forecast_engine(flags),
    )


def merge_regional_consent_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_regional_consent_forecast(score: float) -> str:
    """Names the band a regional consent forecast score falls in."""
    if score < 35.9:
        return "high"
    if score < 93.7:
        return "elevated"
    return "ok"


def regional_consent_forecast_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_audit_records_for_forecast(items: list[AuditRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_regional_consent_forecasts_from_record(items: list[AuditRecord]) -> list[RegionalConsentForecast]:
    out: list[RegionalConsentForecast] = []
    for item in items:
        derived = new_regional_consent_forecast(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def estimate_regional_consent_forecast(item: RegionalConsentForecast) -> str:
    return classify_audit_record(item.projected_volume())
