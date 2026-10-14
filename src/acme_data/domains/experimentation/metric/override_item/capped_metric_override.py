"""Capped metric overrides: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.adjustment.primary_experiment_adjustment import (
    PrimaryExperimentAdjustment,
    primary_experiment_adjustment_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedMetricOverrideStatus(StrEnum):
    """Where a capped metric override is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedMetricOverride:
    """One capped metric override, with what the planners need to act on it."""

    code: str
    title: str
    window_days: int
    locale: str
    channel: str
    external_ref: str
    status: CappedMetricOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedMetricOverrideStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedMetricOverrideStatus) -> bool:
        match self.status:
            case CappedMetricOverrideStatus.CREATED:
                return next_ == CappedMetricOverrideStatus.PUBLISHED or next_ == CappedMetricOverrideStatus.RETIRED
            case CappedMetricOverrideStatus.VALIDATED:
                match next_:
                    case CappedMetricOverrideStatus.PUBLISHED | CappedMetricOverrideStatus.RETIRED:
                        return True
                return False
            case CappedMetricOverrideStatus.PUBLISHED:
                match next_:
                    case CappedMetricOverrideStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedMetricOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped metric override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> CappedMetricOverride:
        return CappedMetricOverride(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            locale=self.locale,
            channel=self.channel,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_capped_metric_override(code: str, title: str) -> CappedMetricOverride:
    """Starts a capped metric override in status created."""
    return CappedMetricOverride(
        code=code,
        title=title,
        window_days=0,
        locale="",
        channel="",
        external_ref="",
        status=CappedMetricOverrideStatus.CREATED,
    )


class CappedMetricOverrideRule(Protocol):
    """A rule a capped metric override must pass. Check returns its problems, or none."""

    def check(self, item: CappedMetricOverride) -> list[str]: ...


@dataclass
class CappedMetricOverrideChannelLengthRule:
    max_length: int

    def check(self, item: CappedMetricOverride) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedMetricOverrideRequiredLocaleRule:
    message: str

    def check(self, item: CappedMetricOverride) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedMetricOverrideAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: CappedMetricOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is inconsistent"]
        return []


@dataclass
class CappedMetricOverrideValidator:
    """Runs every rule of a capped metric override."""

    rules: list[CappedMetricOverrideRule]

    def validate(self, item: CappedMetricOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedMetricOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedMetricOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_metric_override_validator() -> CappedMetricOverrideValidator:
    return CappedMetricOverrideValidator(
        rules=[CappedMetricOverrideChannelLengthRule(max_length=16), CappedMetricOverrideRequiredLocaleRule(message="capped metric override needs a value"), CappedMetricOverrideAllowedExternalRefRule(allowed=["pending", "strict", "batched"])],
    )


class CappedMetricOverrideStore(Protocol):
    """Keeps capped metric overrides by code."""

    def find(self, code: str) -> CappedMetricOverride | None: ...

    def save(self, item: CappedMetricOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedMetricOverride]: ...


@dataclass
class MemoryCappedMetricOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedMetricOverride]
    order: list[str]

    def find(self, code: str) -> CappedMetricOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedMetricOverride) -> None:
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

    def list(self) -> list[CappedMetricOverride]:
        out: list[CappedMetricOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_metric_override_store() -> CappedMetricOverrideStore:
    return MemoryCappedMetricOverrideStore(items={}, order=[])


@dataclass
class CachedCappedMetricOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedMetricOverrideStore
    entries: dict[str, CappedMetricOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedMetricOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedMetricOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedMetricOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedMetricOverride]:
        return self.inner.list()


def new_cached_capped_metric_override_store(
    inner: MemoryCappedMetricOverrideStore,
    ttl: int,
    clock: Clock,
) -> CappedMetricOverrideStore:
    return CachedCappedMetricOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedMetricOverrideQuery:
    """Selects capped metric overrides. Empty fields match all."""

    locale: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedMetricOverride) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedMetricOverride]) -> list[CappedMetricOverride]:
        matched: list[CappedMetricOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_metric_overrides(
    store: CappedMetricOverrideStore,
    query: CappedMetricOverrideQuery,
) -> list[CappedMetricOverride]:
    return query.apply(store.list())


class CappedMetricOverrideAdjuster(Protocol):
    """One step of the capped metric override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedMetricOverride, value: float) -> float: ...


@dataclass
class RoundingCappedMetricOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedMetricOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapCappedMetricOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedMetricOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredCappedMetricOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedMetricOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedMetricOverrideEngine:
    """Runs the capped metric override steps in order and keeps a trace of each."""

    steps: list[CappedMetricOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedMetricOverride) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedMetricOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_metric_override_engine() -> CappedMetricOverrideEngine:
    return CappedMetricOverrideEngine(
        steps=[RoundingCappedMetricOverrideAdjuster(step=0.05), CapCappedMetricOverrideAdjuster(cap=21945.0), TieredCappedMetricOverrideAdjuster(bounds=[1974.0, 4876.0, 6888.0, 8892.0], rates=[0.89, 1.01, 1.16, 1.2])],
        trace=[],
        floor=4.4,
        ceiling=17487.3,
    )


@dataclass
class CappedMetricOverrideView:
    """How screens and exports show a capped metric override."""

    code: str
    title_text: str
    window_days: str
    locale: str
    channel_text: str
    external_ref_text: str
    status_label: str


def to_capped_metric_override_view(item: CappedMetricOverride) -> CappedMetricOverrideView:
    return CappedMetricOverrideView(
        code=truncate(item.code, 64),
        title_text=item.title,
        window_days=str(item.window_days),
        locale=item.locale,
        channel_text=item.channel,
        external_ref_text=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_capped_metric_override_views(items: list[CappedMetricOverride]) -> list[CappedMetricOverrideView]:
    views: list[CappedMetricOverrideView] = []
    for item in items:
        views.append(to_capped_metric_override_view(item))
    return views


def sum_capped_metric_override_view(view: CappedMetricOverrideView) -> float:
    parsed_window_days = int(view.window_days)
    return float(parsed_window_days)


@dataclass
class CappedMetricOverrideReport:
    """Totals of capped metric overrides by locale."""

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


def build_capped_metric_override_report(
    title: str,
    items: list[CappedMetricOverride],
    clock: Clock,
) -> CappedMetricOverrideReport:
    groups: dict[str, list[CappedMetricOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedMetricOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return CappedMetricOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_metric_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30931.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30931.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_capped_metric_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_capped_metric_override(score: float) -> str:
    """Names the band a capped metric override score falls in."""
    if score < 44.4:
        return "high"
    if score < 70.1:
        return "ok"
    return "critical"


def normalize_capped_metric_override_code(code: str) -> str:
    """Puts a capped metric override code in its canonical CMO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CMO-"):
        return clean
    return f"CMO-{clean.replace(' ', '-')}"


def summarize_primary_experiment_adjustments_for_override(
    items: list[PrimaryExperimentAdjustment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_capped_metric_overrides_from_adjustment(
    items: list[PrimaryExperimentAdjustment],
) -> list[CappedMetricOverride]:
    out: list[CappedMetricOverride] = []
    for item in items:
        derived = new_capped_metric_override(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_capped_metric_override(item: CappedMetricOverride) -> str:
    return primary_experiment_adjustment_bucket(item.measured_value())
