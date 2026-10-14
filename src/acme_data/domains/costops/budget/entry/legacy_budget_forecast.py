"""Legacy budget forecasts: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyBudgetForecastStatus(StrEnum):
    """Where a legacy budget forecast is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyBudgetForecast:
    """A legacy budget forecast as the budget team keeps it."""

    code: str
    label: str
    batch_size: int
    tags: list[str]
    freshness_hours: int
    approved: bool
    timezone: str
    ratio: float
    unit: str
    contact_email: str
    phone: str
    status: LegacyBudgetForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyBudgetForecastStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyBudgetForecastStatus) -> bool:
        match self.status:
            case LegacyBudgetForecastStatus.CREATED:
                return next_ == LegacyBudgetForecastStatus.VALIDATED or next_ == LegacyBudgetForecastStatus.RETIRED
            case LegacyBudgetForecastStatus.VALIDATED:
                return next_ == LegacyBudgetForecastStatus.PUBLISHED or next_ == LegacyBudgetForecastStatus.RETIRED
            case LegacyBudgetForecastStatus.PUBLISHED:
                return next_ == LegacyBudgetForecastStatus.RETIRED
        return False

    def move_to(self, next_: LegacyBudgetForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy budget forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy budget forecast'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_total(self) -> float:
        return round(self.ratio - float(self.freshness_hours), 2)

    def copy(self) -> LegacyBudgetForecast:
        return LegacyBudgetForecast(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            tags=self.tags,
            freshness_hours=self.freshness_hours,
            approved=self.approved,
            timezone=self.timezone,
            ratio=self.ratio,
            unit=self.unit,
            contact_email=self.contact_email,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_legacy_budget_forecast(code: str, label: str) -> LegacyBudgetForecast:
    """Starts a legacy budget forecast in status created."""
    return LegacyBudgetForecast(
        code=code,
        label=label,
        batch_size=0,
        tags=[],
        freshness_hours=0,
        approved=False,
        timezone="",
        ratio=0.0,
        unit="",
        contact_email="",
        phone="",
        status=LegacyBudgetForecastStatus.CREATED,
    )


class LegacyBudgetForecastStore(Protocol):
    """Keeps legacy budget forecasts by code."""

    def find(self, code: str) -> LegacyBudgetForecast | None: ...

    def save(self, item: LegacyBudgetForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyBudgetForecast]: ...


@dataclass
class MemoryLegacyBudgetForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyBudgetForecast]
    order: list[str]

    def find(self, code: str) -> LegacyBudgetForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyBudgetForecast) -> None:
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

    def list(self) -> list[LegacyBudgetForecast]:
        out: list[LegacyBudgetForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_budget_forecast_store() -> LegacyBudgetForecastStore:
    return MemoryLegacyBudgetForecastStore(items={}, order=[])


@dataclass
class CachedLegacyBudgetForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyBudgetForecastStore
    entries: dict[str, LegacyBudgetForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyBudgetForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyBudgetForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyBudgetForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyBudgetForecast]:
        return self.inner.list()


def new_cached_legacy_budget_forecast_store(
    inner: MemoryLegacyBudgetForecastStore,
    ttl: int,
    clock: Clock,
) -> LegacyBudgetForecastStore:
    return CachedLegacyBudgetForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyBudgetForecastQuery:
    """Selects legacy budget forecasts. Empty fields match all."""

    unit: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyBudgetForecast) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyBudgetForecast]) -> list[LegacyBudgetForecast]:
        matched: list[LegacyBudgetForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_budget_forecasts(
    store: LegacyBudgetForecastStore,
    query: LegacyBudgetForecastQuery,
) -> list[LegacyBudgetForecast]:
    return query.apply(store.list())


@dataclass
class LegacyBudgetForecastView:
    """How screens and exports show a legacy budget forecast."""

    code_text: str
    label_text: str
    batch_size_text: str
    freshness_hours: str
    approved: str
    timezone: str
    ratio: str
    unit: str
    contact_email: str
    phone: str
    status_label: str


def to_legacy_budget_forecast_view(item: LegacyBudgetForecast) -> LegacyBudgetForecastView:
    return LegacyBudgetForecastView(
        code_text=truncate(item.code, 40),
        label_text=truncate(item.label, 64),
        batch_size_text=str(item.batch_size),
        freshness_hours=str(item.freshness_hours),
        approved=f"{item.approved}",
        timezone=item.timezone,
        ratio=format(item.ratio, ".2f"),
        unit=item.unit,
        contact_email=item.contact_email,
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_budget_forecast_views(items: list[LegacyBudgetForecast]) -> list[LegacyBudgetForecastView]:
    views: list[LegacyBudgetForecastView] = []
    for item in items:
        views.append(to_legacy_budget_forecast_view(item))
    return views


def sum_legacy_budget_forecast_view(view: LegacyBudgetForecastView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_ratio = float(view.ratio)
    return float(parsed_batch_size) + float(parsed_freshness_hours) + parsed_ratio


@dataclass
class LegacyBudgetForecastReport:
    """Totals of legacy budget forecasts by unit."""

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


def build_legacy_budget_forecast_report(
    title: str,
    items: list[LegacyBudgetForecast],
    clock: Clock,
) -> LegacyBudgetForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return LegacyBudgetForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_budget_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46439.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46439.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_legacy_budget_forecast(score: float) -> str:
    """Names the band a legacy budget forecast score falls in."""
    if score < 2.6:
        return "elevated"
    if score < 7.0:
        return "medium"
    if score < 27.6:
        return "minimal"
    if score < 87.1:
        return "high"
    return "watch"


def probe_legacy_budget_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-budget-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_legacy_budget_forecast_code(code: str) -> str:
    """Puts a legacy budget forecast code in its canonical LBF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LBF-"):
        return clean
    return f"LBF-{clean.replace(' ', '-')}"
