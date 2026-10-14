"""Fallback chargeback forecasts: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackChargebackForecastStatus(StrEnum):
    """Where a fallback chargeback forecast is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackChargebackForecast:
    """The record of a fallback chargeback forecast and its current status."""

    code: str
    label: str
    row_count: int
    contact_email: str
    limit: int
    status: FallbackChargebackForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackChargebackForecastStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackChargebackForecastStatus) -> bool:
        match self.status:
            case FallbackChargebackForecastStatus.IDLE:
                match next_:
                    case FallbackChargebackForecastStatus.WARMING | FallbackChargebackForecastStatus.READY:
                        return True
                return False
            case FallbackChargebackForecastStatus.WARMING:
                return next_ == FallbackChargebackForecastStatus.READY or next_ == FallbackChargebackForecastStatus.STOPPED
            case FallbackChargebackForecastStatus.READY:
                match next_:
                    case FallbackChargebackForecastStatus.DRAINING | FallbackChargebackForecastStatus.STOPPED:
                        return True
                return False
            case FallbackChargebackForecastStatus.DRAINING:
                match next_:
                    case FallbackChargebackForecastStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackChargebackForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback chargeback forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_load(self) -> float:
        return round(float(self.row_count) + float(self.limit), 2)

    def copy(self) -> FallbackChargebackForecast:
        return FallbackChargebackForecast(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            contact_email=self.contact_email,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_chargeback_forecast(code: str, label: str) -> FallbackChargebackForecast:
    """Starts a fallback chargeback forecast in status idle."""
    return FallbackChargebackForecast(
        code=code,
        label=label,
        row_count=0,
        contact_email="",
        limit=0,
        status=FallbackChargebackForecastStatus.IDLE,
    )


class FallbackChargebackForecastRule(Protocol):
    """A rule a fallback chargeback forecast must pass. Check returns its problems, or none."""

    def check(self, item: FallbackChargebackForecast) -> list[str]: ...


@dataclass
class FallbackChargebackForecastRequiredContactEmailRule:
    message: str

    def check(self, item: FallbackChargebackForecast) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackChargebackForecastRequiredLabelRule:
    message: str

    def check(self, item: FallbackChargebackForecast) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackChargebackForecastLimitRangeRule:
    min: int
    max: int

    def check(self, item: FallbackChargebackForecast) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class FallbackChargebackForecastRowCountRangeRule:
    min: int
    max: int

    def check(self, item: FallbackChargebackForecast) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class FallbackChargebackForecastAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: FallbackChargebackForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is above maximum"]
        return []


@dataclass
class FallbackChargebackForecastValidator:
    """Runs every rule of a fallback chargeback forecast."""

    rules: list[FallbackChargebackForecastRule]

    def validate(self, item: FallbackChargebackForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackChargebackForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackChargebackForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_chargeback_forecast_validator() -> FallbackChargebackForecastValidator:
    return FallbackChargebackForecastValidator(
        rules=[FallbackChargebackForecastRequiredContactEmailRule(message="fallback chargeback forecast needs this field"), FallbackChargebackForecastRequiredLabelRule(message="fallback chargeback forecast needs an entry"), FallbackChargebackForecastLimitRangeRule(min=1000, max=86400), FallbackChargebackForecastRowCountRangeRule(min=32, max=3600), FallbackChargebackForecastAllowedContactEmailRule(allowed=["weighted"])],
    )


class FallbackChargebackForecastStore(Protocol):
    """Keeps fallback chargeback forecasts by code."""

    def find(self, code: str) -> FallbackChargebackForecast | None: ...

    def save(self, item: FallbackChargebackForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackChargebackForecast]: ...


@dataclass
class MemoryFallbackChargebackForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackChargebackForecast]
    order: list[str]

    def find(self, code: str) -> FallbackChargebackForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackChargebackForecast) -> None:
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

    def list(self) -> list[FallbackChargebackForecast]:
        out: list[FallbackChargebackForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_chargeback_forecast_store() -> FallbackChargebackForecastStore:
    return MemoryFallbackChargebackForecastStore(items={}, order=[])


@dataclass
class CachedFallbackChargebackForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackChargebackForecastStore
    entries: dict[str, FallbackChargebackForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackChargebackForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackChargebackForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackChargebackForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackChargebackForecast]:
        return self.inner.list()


def new_cached_fallback_chargeback_forecast_store(
    inner: MemoryFallbackChargebackForecastStore,
    ttl: int,
    clock: Clock,
) -> FallbackChargebackForecastStore:
    return CachedFallbackChargebackForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackChargebackForecastQuery:
    """Selects fallback chargeback forecasts. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackChargebackForecast) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackChargebackForecast]) -> list[FallbackChargebackForecast]:
        matched: list[FallbackChargebackForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_chargeback_forecasts(
    store: FallbackChargebackForecastStore,
    query: FallbackChargebackForecastQuery,
) -> list[FallbackChargebackForecast]:
    return query.apply(store.list())


@dataclass
class FallbackChargebackForecastView:
    """How screens and exports show a fallback chargeback forecast."""

    code_text: str
    label: str
    row_count_text: str
    contact_email: str
    limit_text: str
    status_label: str


def to_fallback_chargeback_forecast_view(item: FallbackChargebackForecast) -> FallbackChargebackForecastView:
    return FallbackChargebackForecastView(
        code_text=truncate(item.code, 80),
        label=item.label,
        row_count_text=str(item.row_count),
        contact_email=truncate(item.contact_email, 80),
        limit_text=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_chargeback_forecast_views(
    items: list[FallbackChargebackForecast],
) -> list[FallbackChargebackForecastView]:
    views: list[FallbackChargebackForecastView] = []
    for item in items:
        views.append(to_fallback_chargeback_forecast_view(item))
    return views


def sum_fallback_chargeback_forecast_view(view: FallbackChargebackForecastView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_limit = int(view.limit_text)
    return float(parsed_row_count) + float(parsed_limit)


@dataclass
class FallbackChargebackForecastReport:
    """Totals of fallback chargeback forecasts by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_fallback_chargeback_forecast_report(
    title: str,
    items: list[FallbackChargebackForecast],
    clock: Clock,
) -> FallbackChargebackForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return FallbackChargebackForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_fallback_chargeback_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-chargeback-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_fallback_chargeback_forecast_code(code: str) -> str:
    """Puts a fallback chargeback forecast code in its canonical FCF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FCF-"):
        return clean
    return f"FCF-{clean.replace(' ', '-')}"


def fallback_chargeback_forecast_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
