"""Glossary term forecasts: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.bundle.certification_forecast import (
    CertificationForecast,
    classify_certification_forecast,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlossaryTermForecastStatus(StrEnum):
    """Where a glossary term forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlossaryTermForecast:
    """The record of a glossary term forecast and its current status."""

    code: str
    title: str
    segment: str
    feature_name: str
    unit: str
    retries: int
    status: GlossaryTermForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermForecastStatus) -> bool:
        match self.status:
            case GlossaryTermForecastStatus.DRAFT:
                match next_:
                    case GlossaryTermForecastStatus.PENDING | GlossaryTermForecastStatus.SUSPENDED:
                        return True
                return False
            case GlossaryTermForecastStatus.PENDING:
                match next_:
                    case GlossaryTermForecastStatus.ACTIVE:
                        return True
                return False
            case GlossaryTermForecastStatus.ACTIVE:
                match next_:
                    case GlossaryTermForecastStatus.CLOSED:
                        return True
                return False
            case GlossaryTermForecastStatus.SUSPENDED:
                return next_ == GlossaryTermForecastStatus.CLOSED
        return False

    def move_to(self, next_: GlossaryTermForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'glossary term forecast'} {self.code}"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> GlossaryTermForecast:
        return GlossaryTermForecast(
            code=self.code,
            title=self.title,
            segment=self.segment,
            feature_name=self.feature_name,
            unit=self.unit,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_glossary_term_forecast(code: str, title: str) -> GlossaryTermForecast:
    """Starts a glossary term forecast in status draft."""
    return GlossaryTermForecast(
        code=code,
        title=title,
        segment="",
        feature_name="",
        unit="",
        retries=0,
        status=GlossaryTermForecastStatus.DRAFT,
    )


class GlossaryTermForecastRule(Protocol):
    """A rule a glossary term forecast must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermForecast) -> list[str]: ...


@dataclass
class GlossaryTermForecastRequiredSegmentRule:
    message: str

    def check(self, item: GlossaryTermForecast) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermForecastTitleLengthRule:
    max_length: int

    def check(self, item: GlossaryTermForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermForecastRetriesRangeRule:
    min: int
    max: int

    def check(self, item: GlossaryTermForecast) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class GlossaryTermForecastValidator:
    """Runs every rule of a glossary term forecast."""

    rules: list[GlossaryTermForecastRule]

    def validate(self, item: GlossaryTermForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlossaryTermForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_forecast_validator() -> GlossaryTermForecastValidator:
    return GlossaryTermForecastValidator(
        rules=[GlossaryTermForecastRequiredSegmentRule(message="glossary term forecast needs this field"), GlossaryTermForecastTitleLengthRule(max_length=120), GlossaryTermForecastRetriesRangeRule(min=16, max=16)],
    )


class GlossaryTermForecastStore(Protocol):
    """Keeps glossary term forecasts by code."""

    def find(self, code: str) -> GlossaryTermForecast | None: ...

    def save(self, item: GlossaryTermForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermForecast]: ...


@dataclass
class MemoryGlossaryTermForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermForecast]
    order: list[str]

    def find(self, code: str) -> GlossaryTermForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermForecast) -> None:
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

    def list(self) -> list[GlossaryTermForecast]:
        out: list[GlossaryTermForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_forecast_store() -> GlossaryTermForecastStore:
    return MemoryGlossaryTermForecastStore(items={}, order=[])


@dataclass
class CachedGlossaryTermForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermForecastStore
    entries: dict[str, GlossaryTermForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermForecast]:
        return self.inner.list()


def new_cached_glossary_term_forecast_store(
    inner: MemoryGlossaryTermForecastStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermForecastStore:
    return CachedGlossaryTermForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermForecastQuery:
    """Selects glossary term forecasts. Empty fields match all."""

    segment: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermForecast) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermForecast]) -> list[GlossaryTermForecast]:
        matched: list[GlossaryTermForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_forecasts(
    store: GlossaryTermForecastStore,
    query: GlossaryTermForecastQuery,
) -> list[GlossaryTermForecast]:
    return query.apply(store.list())


@dataclass
class GlossaryTermForecastView:
    """How screens and exports show a glossary term forecast."""

    code: str
    title: str
    segment: str
    feature_name: str
    unit: str
    retries: str
    status_label: str


def to_glossary_term_forecast_view(item: GlossaryTermForecast) -> GlossaryTermForecastView:
    return GlossaryTermForecastView(
        code=item.code,
        title=item.title,
        segment=item.segment,
        feature_name=item.feature_name,
        unit=item.unit,
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_forecast_views(items: list[GlossaryTermForecast]) -> list[GlossaryTermForecastView]:
    views: list[GlossaryTermForecastView] = []
    for item in items:
        views.append(to_glossary_term_forecast_view(item))
    return views


def sum_glossary_term_forecast_view(view: GlossaryTermForecastView) -> float:
    parsed_retries = int(view.retries)
    return float(parsed_retries)


@dataclass
class GlossaryTermForecastReport:
    """Totals of glossary term forecasts by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_glossary_term_forecast_report(
    title: str,
    items: list[GlossaryTermForecast],
    clock: Clock,
) -> GlossaryTermForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return GlossaryTermForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlossaryTermForecastManager:
    """Moves glossary term forecasts through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermForecastStore
    validator: GlossaryTermForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermForecastStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermForecastStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_glossary_term_forecast_manager(
    store: GlossaryTermForecastStore,
    clock: Clock,
) -> GlossaryTermForecastManager:
    return GlossaryTermForecastManager(
        store=store,
        validator=default_glossary_term_forecast_validator(),
        clock=clock,
        journal=[],
    )


def classify_glossary_term_forecast(score: float) -> str:
    """Names the band a glossary term forecast score falls in."""
    if score < 5.7:
        return "ok"
    if score < 51.4:
        return "low"
    if score < 67.5:
        return "high"
    if score < 91.2:
        return "minimal"
    return "elevated"


def glossary_term_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def glossary_term_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def glossary_term_forecast_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_certification_forecasts_for_forecast(items: list[CertificationForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_glossary_term_forecasts_from_forecast(items: list[CertificationForecast]) -> list[GlossaryTermForecast]:
    out: list[GlossaryTermForecast] = []
    for item in items:
        derived = new_glossary_term_forecast(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def settle_glossary_term_forecast(item: GlossaryTermForecast) -> str:
    return classify_certification_forecast(item.measured_value())
