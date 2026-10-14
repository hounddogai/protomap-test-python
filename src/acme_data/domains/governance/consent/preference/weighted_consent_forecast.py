"""Weighted consent forecasts: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.forecast.audit_forecast import AuditForecast
from acme_data.domains.governance.audit.forecast.lenient_audit_checkpoint import lenient_audit_checkpoint_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedConsentForecastStatus(StrEnum):
    """Where a weighted consent forecast is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedConsentForecast:
    """A weighted consent forecast as the consent team keeps it."""

    code: str
    label: str
    tags: list[str]
    row_count: int
    visible: bool
    name: str
    status: WeightedConsentForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedConsentForecastStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedConsentForecastStatus) -> bool:
        match self.status:
            case WeightedConsentForecastStatus.NEW:
                match next_:
                    case WeightedConsentForecastStatus.RUNNING:
                        return True
                return False
            case WeightedConsentForecastStatus.QUEUED:
                return next_ == WeightedConsentForecastStatus.RUNNING or next_ == WeightedConsentForecastStatus.DONE
            case WeightedConsentForecastStatus.RUNNING:
                match next_:
                    case WeightedConsentForecastStatus.FAILED:
                        return True
                return False
            case WeightedConsentForecastStatus.DONE:
                return next_ == WeightedConsentForecastStatus.FAILED
        return False

    def move_to(self, next_: WeightedConsentForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted consent forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.row_count)

    def copy(self) -> WeightedConsentForecast:
        return WeightedConsentForecast(
            code=self.code,
            label=self.label,
            tags=self.tags,
            row_count=self.row_count,
            visible=self.visible,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_consent_forecast(code: str, label: str) -> WeightedConsentForecast:
    """Starts a weighted consent forecast in status new."""
    return WeightedConsentForecast(
        code=code,
        label=label,
        tags=[],
        row_count=0,
        visible=False,
        name="",
        status=WeightedConsentForecastStatus.NEW,
    )


class WeightedConsentForecastRule(Protocol):
    """A rule a weighted consent forecast must pass. Check returns its problems, or none."""

    def check(self, item: WeightedConsentForecast) -> list[str]: ...


@dataclass
class WeightedConsentForecastRequiredLabelRule:
    message: str

    def check(self, item: WeightedConsentForecast) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedConsentForecastAllowedNameRule:
    allowed: list[str]

    def check(self, item: WeightedConsentForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class WeightedConsentForecastNameLengthRule:
    max_length: int

    def check(self, item: WeightedConsentForecast) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedConsentForecastRowCountRangeRule:
    min: int
    max: int

    def check(self, item: WeightedConsentForecast) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedConsentForecastValidator:
    """Runs every rule of a weighted consent forecast."""

    rules: list[WeightedConsentForecastRule]

    def validate(self, item: WeightedConsentForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedConsentForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedConsentForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_consent_forecast_validator() -> WeightedConsentForecastValidator:
    return WeightedConsentForecastValidator(
        rules=[WeightedConsentForecastRequiredLabelRule(message="weighted consent forecast needs this field"), WeightedConsentForecastAllowedNameRule(allowed=["tiered", "capped"]), WeightedConsentForecastNameLengthRule(max_length=86400), WeightedConsentForecastRowCountRangeRule(min=80, max=86400)],
    )


class WeightedConsentForecastStore(Protocol):
    """Keeps weighted consent forecasts by code."""

    def find(self, code: str) -> WeightedConsentForecast | None: ...

    def save(self, item: WeightedConsentForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedConsentForecast]: ...


@dataclass
class MemoryWeightedConsentForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedConsentForecast]
    order: list[str]

    def find(self, code: str) -> WeightedConsentForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedConsentForecast) -> None:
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

    def list(self) -> list[WeightedConsentForecast]:
        out: list[WeightedConsentForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_consent_forecast_store() -> WeightedConsentForecastStore:
    return MemoryWeightedConsentForecastStore(items={}, order=[])


@dataclass
class CachedWeightedConsentForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedConsentForecastStore
    entries: dict[str, WeightedConsentForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedConsentForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedConsentForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedConsentForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedConsentForecast]:
        return self.inner.list()


def new_cached_weighted_consent_forecast_store(
    inner: MemoryWeightedConsentForecastStore,
    ttl: int,
    clock: Clock,
) -> WeightedConsentForecastStore:
    return CachedWeightedConsentForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedConsentForecastQuery:
    """Selects weighted consent forecasts. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedConsentForecast) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedConsentForecast]) -> list[WeightedConsentForecast]:
        matched: list[WeightedConsentForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_consent_forecasts(
    store: WeightedConsentForecastStore,
    query: WeightedConsentForecastQuery,
) -> list[WeightedConsentForecast]:
    return query.apply(store.list())


class WeightedConsentForecastStep(Protocol):
    """One step of the weighted consent forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedConsentForecast, value: float) -> float: ...


@dataclass
class WeightedConsentForecastRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: WeightedConsentForecast, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class FlaggedWeightedConsentForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedConsentForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedConsentForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedConsentForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedConsentForecastEngine:
    """Runs the weighted consent forecast steps in order and keeps a trace of each."""

    steps: list[WeightedConsentForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedConsentForecast) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedConsentForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_consent_forecast_engine(flags: Registry) -> WeightedConsentForecastEngine:
    return WeightedConsentForecastEngine(
        steps=[WeightedConsentForecastRowCountOffsetAdjuster(weight=0.59), FlaggedWeightedConsentForecastAdjuster(flags=flags, flag="weighted-consent-forecast-batched", percent=8.6), MinimumWeightedConsentForecastAdjuster(minimum=10.0)],
        trace=[],
        floor=4.4,
        ceiling=21921.0,
    )


@dataclass
class WeightedConsentForecastView:
    """How screens and exports show a weighted consent forecast."""

    code: str
    label_text: str
    row_count_text: str
    visible: str
    name: str
    status_label: str


def to_weighted_consent_forecast_view(item: WeightedConsentForecast) -> WeightedConsentForecastView:
    return WeightedConsentForecastView(
        code=truncate(item.code, 64),
        label_text=item.label,
        row_count_text=str(item.row_count),
        visible=f"{item.visible}",
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_consent_forecast_views(items: list[WeightedConsentForecast]) -> list[WeightedConsentForecastView]:
    views: list[WeightedConsentForecastView] = []
    for item in items:
        views.append(to_weighted_consent_forecast_view(item))
    return views


def sum_weighted_consent_forecast_view(view: WeightedConsentForecastView) -> float:
    parsed_row_count = int(view.row_count_text)
    return float(parsed_row_count)


@dataclass
class WeightedConsentForecastReport:
    """Totals of weighted consent forecasts by label."""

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


def build_weighted_consent_forecast_report(
    title: str,
    items: list[WeightedConsentForecast],
    clock: Clock,
) -> WeightedConsentForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedConsentForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_weighted_consent_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-consent-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_weighted_consent_forecast_code(code: str) -> str:
    """Puts a weighted consent forecast code in its canonical WCF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCF-"):
        return clean
    return f"WCF-{clean.replace(' ', '-')}"


def weighted_consent_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_audit_forecasts_for_forecast(items: list[AuditForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_consent_forecasts_from_forecast(items: list[AuditForecast]) -> list[WeightedConsentForecast]:
    out: list[WeightedConsentForecast] = []
    for item in items:
        derived = new_weighted_consent_forecast(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_weighted_consent_forecast(item: WeightedConsentForecast) -> str:
    return lenient_audit_checkpoint_bucket(item.measured_value())
