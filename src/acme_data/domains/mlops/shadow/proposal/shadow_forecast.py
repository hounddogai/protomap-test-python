"""Shadow forecasts: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.proposal.feature_view_proposal import (
    FeatureViewProposal,
    classify_feature_view_proposal,
)
from acme_data.domains.mlops.training_run.batch.training_run_manifest import TrainingRunManifest
from acme_data.domains.mlops.training_run.batch.training_run_window import classify_training_run_window
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ShadowForecastStatus(StrEnum):
    """Where a shadow forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ShadowForecast:
    """One shadow forecast, with what the planners need to act on it."""

    code: str
    title: str
    column: str
    feature_name: str
    owner_team: str
    updated_at: int
    freshness_hours: int
    status: ShadowForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ShadowForecastStatus) -> bool:
        match self.status:
            case ShadowForecastStatus.REQUESTED:
                return next_ == ShadowForecastStatus.REVOKED or next_ == ShadowForecastStatus.EXPIRED
            case ShadowForecastStatus.GRANTED:
                match next_:
                    case ShadowForecastStatus.REVOKED | ShadowForecastStatus.EXPIRED:
                        return True
                return False
            case ShadowForecastStatus.REVOKED:
                match next_:
                    case ShadowForecastStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ShadowForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'shadow forecast'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.updated_at) - float(self.freshness_hours), 2)

    def copy(self) -> ShadowForecast:
        return ShadowForecast(
            code=self.code,
            title=self.title,
            column=self.column,
            feature_name=self.feature_name,
            owner_team=self.owner_team,
            updated_at=self.updated_at,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_shadow_forecast(code: str, title: str) -> ShadowForecast:
    """Starts a shadow forecast in status requested."""
    return ShadowForecast(
        code=code,
        title=title,
        column="",
        feature_name="",
        owner_team="",
        updated_at=0,
        freshness_hours=0,
        status=ShadowForecastStatus.REQUESTED,
    )


class ShadowForecastRule(Protocol):
    """A rule a shadow forecast must pass. Check returns its problems, or none."""

    def check(self, item: ShadowForecast) -> list[str]: ...


@dataclass
class ShadowForecastRequiredColumnRule:
    message: str

    def check(self, item: ShadowForecast) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowForecastUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ShadowForecast) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class ShadowForecastCodeLengthRule:
    max_length: int

    def check(self, item: ShadowForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowForecastFeatureNameLengthRule:
    max_length: int

    def check(self, item: ShadowForecast) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowForecastValidator:
    """Runs every rule of a shadow forecast."""

    rules: list[ShadowForecastRule]

    def validate(self, item: ShadowForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ShadowForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_forecast_validator() -> ShadowForecastValidator:
    return ShadowForecastValidator(
        rules=[ShadowForecastRequiredColumnRule(message="shadow forecast needs a value"), ShadowForecastUpdatedAtRangeRule(min=255, max=86400), ShadowForecastCodeLengthRule(max_length=255), ShadowForecastFeatureNameLengthRule(max_length=64)],
    )


class ShadowForecastStore(Protocol):
    """Keeps shadow forecasts by code."""

    def find(self, code: str) -> ShadowForecast | None: ...

    def save(self, item: ShadowForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowForecast]: ...


@dataclass
class MemoryShadowForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowForecast]
    order: list[str]

    def find(self, code: str) -> ShadowForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowForecast) -> None:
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

    def list(self) -> list[ShadowForecast]:
        out: list[ShadowForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_forecast_store() -> ShadowForecastStore:
    return MemoryShadowForecastStore(items={}, order=[])


@dataclass
class CachedShadowForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowForecastStore
    entries: dict[str, ShadowForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowForecast]:
        return self.inner.list()


def new_cached_shadow_forecast_store(
    inner: MemoryShadowForecastStore,
    ttl: int,
    clock: Clock,
) -> ShadowForecastStore:
    return CachedShadowForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowForecastQuery:
    """Selects shadow forecasts. Empty fields match all."""

    owner_team: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowForecast) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowForecast]) -> list[ShadowForecast]:
        matched: list[ShadowForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_forecasts(store: ShadowForecastStore, query: ShadowForecastQuery) -> list[ShadowForecast]:
    return query.apply(store.list())


@dataclass
class ShadowForecastView:
    """How screens and exports show a shadow forecast."""

    code: str
    title: str
    column_text: str
    feature_name_text: str
    owner_team: str
    updated_at: str
    freshness_hours_text: str
    status_label: str


def to_shadow_forecast_view(item: ShadowForecast) -> ShadowForecastView:
    return ShadowForecastView(
        code=item.code,
        title=item.title,
        column_text=item.column,
        feature_name_text=item.feature_name,
        owner_team=item.owner_team,
        updated_at=str(item.updated_at),
        freshness_hours_text=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_shadow_forecast_views(items: list[ShadowForecast]) -> list[ShadowForecastView]:
    views: list[ShadowForecastView] = []
    for item in items:
        views.append(to_shadow_forecast_view(item))
    return views


def sum_shadow_forecast_view(view: ShadowForecastView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return float(parsed_updated_at) + float(parsed_freshness_hours)


@dataclass
class ShadowForecastReport:
    """Totals of shadow forecasts by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_shadow_forecast_report(title: str, items: list[ShadowForecast], clock: Clock) -> ShadowForecastReport:
    groups: dict[str, list[ShadowForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ShadowForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return ShadowForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ShadowForecastService:
    """Moves shadow forecasts through their life cycle and keeps a journal of what it did."""

    store: ShadowForecastStore
    validator: ShadowForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowForecastStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowForecastStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_shadow_forecast_service(store: ShadowForecastStore, clock: Clock) -> ShadowForecastService:
    return ShadowForecastService(
        store=store,
        validator=default_shadow_forecast_validator(),
        clock=clock,
        journal=[],
    )


def merge_shadow_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def shadow_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_shadow_forecast(score: float) -> str:
    """Names the band a shadow forecast score falls in."""
    if score < 27.5:
        return "ok"
    if score < 72.9:
        return "medium"
    return "elevated"


def summarize_feature_view_proposals_for_forecast(items: list[FeatureViewProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_shadow_forecasts_from_proposal(items: list[FeatureViewProposal]) -> list[ShadowForecast]:
    out: list[ShadowForecast] = []
    for item in items:
        derived = new_shadow_forecast(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_shadow_forecast(item: ShadowForecast) -> str:
    return classify_feature_view_proposal(item.projected_total())


def summarize_training_run_manifests_for_forecast(items: list[TrainingRunManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_shadow_forecasts_from_manifest(items: list[TrainingRunManifest]) -> list[ShadowForecast]:
    out: list[ShadowForecast] = []
    for item in items:
        derived = new_shadow_forecast(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_shadow_forecast(item: ShadowForecast) -> str:
    return classify_training_run_window(item.projected_total())
