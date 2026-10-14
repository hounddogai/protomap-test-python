"""Seasonal incident checkpoints: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalIncidentCheckpointStatus(StrEnum):
    """Where a seasonal incident checkpoint is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalIncidentCheckpoint:
    """A seasonal incident checkpoint. Its code is unique within a tenant."""

    code: str
    label: str
    freshness_hours: int
    country: str
    watermark: int
    region: str
    amount: float
    model_id: str
    floor_value: float
    rate: float
    expires_at: int
    status: SeasonalIncidentCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalIncidentCheckpointStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalIncidentCheckpointStatus) -> bool:
        match self.status:
            case SeasonalIncidentCheckpointStatus.PROPOSED:
                match next_:
                    case SeasonalIncidentCheckpointStatus.APPROVED | SeasonalIncidentCheckpointStatus.REJECTED:
                        return True
                return False
            case SeasonalIncidentCheckpointStatus.APPROVED:
                match next_:
                    case SeasonalIncidentCheckpointStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalIncidentCheckpointStatus.REJECTED:
                return next_ == SeasonalIncidentCheckpointStatus.WITHDRAWN
        return False

    def move_to(self, next_: SeasonalIncidentCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal incident checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_exposure(self) -> float:
        return round(self.rate * float(self.watermark), 2)

    def copy(self) -> SeasonalIncidentCheckpoint:
        return SeasonalIncidentCheckpoint(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            country=self.country,
            watermark=self.watermark,
            region=self.region,
            amount=self.amount,
            model_id=self.model_id,
            floor_value=self.floor_value,
            rate=self.rate,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_seasonal_incident_checkpoint(code: str, label: str) -> SeasonalIncidentCheckpoint:
    """Starts a seasonal incident checkpoint in status proposed."""
    return SeasonalIncidentCheckpoint(
        code=code,
        label=label,
        freshness_hours=0,
        country="",
        watermark=0,
        region="",
        amount=0.0,
        model_id="",
        floor_value=0.0,
        rate=0.0,
        expires_at=0,
        status=SeasonalIncidentCheckpointStatus.PROPOSED,
    )


class SeasonalIncidentCheckpointRule(Protocol):
    """A rule a seasonal incident checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalIncidentCheckpoint) -> list[str]: ...


@dataclass
class SeasonalIncidentCheckpointFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalIncidentCheckpoint) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalIncidentCheckpointWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalIncidentCheckpoint) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalIncidentCheckpointAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalIncidentCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class SeasonalIncidentCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalIncidentCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalIncidentCheckpointRegionLengthRule:
    max_length: int

    def check(self, item: SeasonalIncidentCheckpoint) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalIncidentCheckpointValidator:
    """Runs every rule of a seasonal incident checkpoint."""

    rules: list[SeasonalIncidentCheckpointRule]

    def validate(self, item: SeasonalIncidentCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalIncidentCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalIncidentCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_incident_checkpoint_validator() -> SeasonalIncidentCheckpointValidator:
    return SeasonalIncidentCheckpointValidator(
        rules=[SeasonalIncidentCheckpointFreshnessHoursRangeRule(min=32, max=3600), SeasonalIncidentCheckpointWatermarkRangeRule(min=16, max=86400), SeasonalIncidentCheckpointAllowedCodeRule(allowed=["capped"]), SeasonalIncidentCheckpointCodePrefixRule(prefix="OPS"), SeasonalIncidentCheckpointRegionLengthRule(max_length=16)],
    )


class SeasonalIncidentCheckpointStore(Protocol):
    """Keeps seasonal incident checkpoints by code."""

    def find(self, code: str) -> SeasonalIncidentCheckpoint | None: ...

    def save(self, item: SeasonalIncidentCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalIncidentCheckpoint]: ...


@dataclass
class MemorySeasonalIncidentCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalIncidentCheckpoint]
    order: list[str]

    def find(self, code: str) -> SeasonalIncidentCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalIncidentCheckpoint) -> None:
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

    def list(self) -> list[SeasonalIncidentCheckpoint]:
        out: list[SeasonalIncidentCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_incident_checkpoint_store() -> SeasonalIncidentCheckpointStore:
    return MemorySeasonalIncidentCheckpointStore(items={}, order=[])


@dataclass
class CachedSeasonalIncidentCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalIncidentCheckpointStore
    entries: dict[str, SeasonalIncidentCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalIncidentCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalIncidentCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalIncidentCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalIncidentCheckpoint]:
        return self.inner.list()


def new_cached_seasonal_incident_checkpoint_store(
    inner: MemorySeasonalIncidentCheckpointStore,
    ttl: int,
    clock: Clock,
) -> SeasonalIncidentCheckpointStore:
    return CachedSeasonalIncidentCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalIncidentCheckpointQuery:
    """Selects seasonal incident checkpoints. Empty fields match all."""

    country: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalIncidentCheckpoint) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalIncidentCheckpoint]) -> list[SeasonalIncidentCheckpoint]:
        matched: list[SeasonalIncidentCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_incident_checkpoints(
    store: SeasonalIncidentCheckpointStore,
    query: SeasonalIncidentCheckpointQuery,
) -> list[SeasonalIncidentCheckpoint]:
    return query.apply(store.list())


@dataclass
class SeasonalIncidentCheckpointView:
    """How screens and exports show a seasonal incident checkpoint."""

    code_text: str
    label: str
    freshness_hours: str
    country: str
    watermark_text: str
    region: str
    amount_text: str
    model_id: str
    floor_value_text: str
    rate_text: str
    expires_at: str
    status_label: str


def to_seasonal_incident_checkpoint_view(item: SeasonalIncidentCheckpoint) -> SeasonalIncidentCheckpointView:
    return SeasonalIncidentCheckpointView(
        code_text=item.code,
        label=item.label,
        freshness_hours=str(item.freshness_hours),
        country=item.country,
        watermark_text=str(item.watermark),
        region=item.region,
        amount_text=format(item.amount, ".2f"),
        model_id=truncate(item.model_id, 120),
        floor_value_text=format(item.floor_value, ".2f"),
        rate_text=format(item.rate, ".2f"),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_incident_checkpoint_views(
    items: list[SeasonalIncidentCheckpoint],
) -> list[SeasonalIncidentCheckpointView]:
    views: list[SeasonalIncidentCheckpointView] = []
    for item in items:
        views.append(to_seasonal_incident_checkpoint_view(item))
    return views


def sum_seasonal_incident_checkpoint_view(view: SeasonalIncidentCheckpointView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_watermark = int(view.watermark_text)
    parsed_amount = float(view.amount_text)
    return float(parsed_freshness_hours) + float(parsed_watermark) + parsed_amount


@dataclass
class SeasonalIncidentCheckpointReport:
    """Totals of seasonal incident checkpoints by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_seasonal_incident_checkpoint_report(
    title: str,
    items: list[SeasonalIncidentCheckpoint],
    clock: Clock,
) -> SeasonalIncidentCheckpointReport:
    groups: dict[str, list[SeasonalIncidentCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalIncidentCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return SeasonalIncidentCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_seasonal_incident_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_seasonal_incident_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-incident-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
