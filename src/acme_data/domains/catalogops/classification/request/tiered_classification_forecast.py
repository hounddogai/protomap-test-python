"""Tiered classification forecasts: the record, its validation rules, stores, calculation, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.slot.certification_draft import CertificationDraft
from acme_data.domains.catalogops.certification.slot.tiered_certification_slot import (
    classify_tiered_certification_slot,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredClassificationForecastStatus(StrEnum):
    """Where a tiered classification forecast is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredClassificationForecast:
    """A tiered classification forecast. Its code is unique within a tenant."""

    code: str
    name: str
    sequence: int
    rate: float
    timezone: str
    notes: str
    locale: str
    status: TieredClassificationForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredClassificationForecastStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredClassificationForecastStatus) -> bool:
        match self.status:
            case TieredClassificationForecastStatus.CREATED:
                match next_:
                    case TieredClassificationForecastStatus.RETIRED:
                        return True
                return False
            case TieredClassificationForecastStatus.VALIDATED:
                return next_ == TieredClassificationForecastStatus.RETIRED
            case TieredClassificationForecastStatus.PUBLISHED:
                match next_:
                    case TieredClassificationForecastStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredClassificationForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered classification forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_volume(self) -> float:
        return round(self.rate - float(self.sequence), 2)

    def copy(self) -> TieredClassificationForecast:
        return TieredClassificationForecast(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            rate=self.rate,
            timezone=self.timezone,
            notes=self.notes,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_tiered_classification_forecast(code: str, name: str) -> TieredClassificationForecast:
    """Starts a tiered classification forecast in status created."""
    return TieredClassificationForecast(
        code=code,
        name=name,
        sequence=0,
        rate=0.0,
        timezone="",
        notes="",
        locale="",
        status=TieredClassificationForecastStatus.CREATED,
    )


class TieredClassificationForecastRule(Protocol):
    """A rule a tiered classification forecast must pass. Check returns its problems, or none."""

    def check(self, item: TieredClassificationForecast) -> list[str]: ...


@dataclass
class TieredClassificationForecastRequiredCodeRule:
    message: str

    def check(self, item: TieredClassificationForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredClassificationForecastRateRangeRule:
    min: float
    max: float

    def check(self, item: TieredClassificationForecast) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class TieredClassificationForecastNotesLengthRule:
    max_length: int

    def check(self, item: TieredClassificationForecast) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredClassificationForecastRequiredNameRule:
    message: str

    def check(self, item: TieredClassificationForecast) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredClassificationForecastValidator:
    """Runs every rule of a tiered classification forecast."""

    rules: list[TieredClassificationForecastRule]

    def validate(self, item: TieredClassificationForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredClassificationForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredClassificationForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_classification_forecast_validator() -> TieredClassificationForecastValidator:
    return TieredClassificationForecastValidator(
        rules=[TieredClassificationForecastRequiredCodeRule(message="tiered classification forecast needs an entry"), TieredClassificationForecastRateRangeRule(min=8.4, max=3635.7), TieredClassificationForecastNotesLengthRule(max_length=3600), TieredClassificationForecastRequiredNameRule(message="tiered classification forecast needs this field")],
    )


class TieredClassificationForecastStore(Protocol):
    """Keeps tiered classification forecasts by code."""

    def find(self, code: str) -> TieredClassificationForecast | None: ...

    def save(self, item: TieredClassificationForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredClassificationForecast]: ...


@dataclass
class MemoryTieredClassificationForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredClassificationForecast]
    order: list[str]

    def find(self, code: str) -> TieredClassificationForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredClassificationForecast) -> None:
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

    def list(self) -> list[TieredClassificationForecast]:
        out: list[TieredClassificationForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_classification_forecast_store() -> TieredClassificationForecastStore:
    return MemoryTieredClassificationForecastStore(items={}, order=[])


@dataclass
class CachedTieredClassificationForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredClassificationForecastStore
    entries: dict[str, TieredClassificationForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredClassificationForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredClassificationForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredClassificationForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredClassificationForecast]:
        return self.inner.list()


def new_cached_tiered_classification_forecast_store(
    inner: MemoryTieredClassificationForecastStore,
    ttl: int,
    clock: Clock,
) -> TieredClassificationForecastStore:
    return CachedTieredClassificationForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredClassificationForecastQuery:
    """Selects tiered classification forecasts. Empty fields match all."""

    locale: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredClassificationForecast) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredClassificationForecast]) -> list[TieredClassificationForecast]:
        matched: list[TieredClassificationForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_classification_forecasts(
    store: TieredClassificationForecastStore,
    query: TieredClassificationForecastQuery,
) -> list[TieredClassificationForecast]:
    return query.apply(store.list())


class TieredClassificationForecastFactor(Protocol):
    """One step of the tiered classification forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredClassificationForecast, value: float) -> float: ...


@dataclass
class RoundingTieredClassificationForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredClassificationForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedTieredClassificationForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredClassificationForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredClassificationForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredClassificationForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredClassificationForecastRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: TieredClassificationForecast, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class LocaleTieredClassificationForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: TieredClassificationForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumTieredClassificationForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredClassificationForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredClassificationForecastEngine:
    """Runs the tiered classification forecast steps in order and keeps a trace of each."""

    steps: list[TieredClassificationForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredClassificationForecast) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[TieredClassificationForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_classification_forecast_engine(flags: Registry) -> TieredClassificationForecastEngine:
    return TieredClassificationForecastEngine(
        steps=[RoundingTieredClassificationForecastAdjuster(step=0.5), FlaggedTieredClassificationForecastAdjuster(flags=flags, flag="tiered-classification-forecast-pending", percent=-7.1), CapTieredClassificationForecastAdjuster(cap=17080.0), TieredClassificationForecastRateOffsetAdjuster(weight=1.57), LocaleTieredClassificationForecastAdjuster(factors={"east": 1.04, "retail": 1.33, "west": 1.34}), MinimumTieredClassificationForecastAdjuster(minimum=43.6)],
        trace=[],
        floor=0.5,
        ceiling=81338.2,
    )


@dataclass
class TieredClassificationForecastReport:
    """Totals of tiered classification forecasts by locale."""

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


def build_tiered_classification_forecast_report(
    title: str,
    items: list[TieredClassificationForecast],
    clock: Clock,
) -> TieredClassificationForecastReport:
    groups: dict[str, list[TieredClassificationForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredClassificationForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return TieredClassificationForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredClassificationForecastService:
    """Moves tiered classification forecasts through their life cycle and keeps a journal of what it did."""

    store: TieredClassificationForecastStore
    validator: TieredClassificationForecastValidator
    clock: Clock
    journal: list[str]
    engine: TieredClassificationForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered classification forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredClassificationForecastStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered classification forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredClassificationForecastStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered classification forecast {code} not found")
        result = self.engine.price(item)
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


def new_tiered_classification_forecast_service(
    store: TieredClassificationForecastStore,
    clock: Clock,
    flags: Registry,
) -> TieredClassificationForecastService:
    return TieredClassificationForecastService(
        store=store,
        validator=default_tiered_classification_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_classification_forecast_engine(flags),
    )


def merge_tiered_classification_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_classification_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def tiered_classification_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6101.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6101.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_tiered_classification_forecast(score: float) -> str:
    """Names the band a tiered classification forecast score falls in."""
    if score < 15.5:
        return "minimal"
    if score < 42.7:
        return "low"
    if score < 46.1:
        return "ok"
    if score < 49.2:
        return "critical"
    return "elevated"


def summarize_certification_drafts_for_forecast(items: list[CertificationDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_tiered_classification_forecasts_from_draft(
    items: list[CertificationDraft],
) -> list[TieredClassificationForecast]:
    out: list[TieredClassificationForecast] = []
    for item in items:
        derived = new_tiered_classification_forecast(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_tiered_classification_forecast(item: TieredClassificationForecast) -> str:
    return classify_tiered_certification_slot(item.adjusted_volume())
