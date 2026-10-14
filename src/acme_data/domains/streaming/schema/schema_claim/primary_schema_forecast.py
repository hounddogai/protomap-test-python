"""Primary schema forecasts: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.schema_quota.legacy_schema_quota import normalize_legacy_schema_quota_code
from acme_data.domains.streaming.schema.schema_quota.lenient_schema_quota import LenientSchemaQuota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimarySchemaForecastStatus(StrEnum):
    """Where a primary schema forecast is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimarySchemaForecast:
    """The record of a primary schema forecast and its current status."""

    code: str
    label: str
    updated_at: int
    margin: float
    segment: str
    threshold: float
    status: PrimarySchemaForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimarySchemaForecastStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimarySchemaForecastStatus) -> bool:
        match self.status:
            case PrimarySchemaForecastStatus.PROPOSED:
                match next_:
                    case PrimarySchemaForecastStatus.REJECTED:
                        return True
                return False
            case PrimarySchemaForecastStatus.APPROVED:
                match next_:
                    case PrimarySchemaForecastStatus.REJECTED | PrimarySchemaForecastStatus.WITHDRAWN:
                        return True
                return False
            case PrimarySchemaForecastStatus.REJECTED:
                match next_:
                    case PrimarySchemaForecastStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PrimarySchemaForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary schema forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_load(self) -> float:
        return round(self.margin - self.threshold, 2)

    def copy(self) -> PrimarySchemaForecast:
        return PrimarySchemaForecast(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            margin=self.margin,
            segment=self.segment,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_primary_schema_forecast(code: str, label: str) -> PrimarySchemaForecast:
    """Starts a primary schema forecast in status proposed."""
    return PrimarySchemaForecast(
        code=code,
        label=label,
        updated_at=0,
        margin=0.0,
        segment="",
        threshold=0.0,
        status=PrimarySchemaForecastStatus.PROPOSED,
    )


class PrimarySchemaForecastRule(Protocol):
    """A rule a primary schema forecast must pass. Check returns its problems, or none."""

    def check(self, item: PrimarySchemaForecast) -> list[str]: ...


@dataclass
class PrimarySchemaForecastSegmentLengthRule:
    max_length: int

    def check(self, item: PrimarySchemaForecast) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimarySchemaForecastCodePrefixRule:
    prefix: str

    def check(self, item: PrimarySchemaForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimarySchemaForecastRequiredCodeRule:
    message: str

    def check(self, item: PrimarySchemaForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimarySchemaForecastValidator:
    """Runs every rule of a primary schema forecast."""

    rules: list[PrimarySchemaForecastRule]

    def validate(self, item: PrimarySchemaForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimarySchemaForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimarySchemaForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_schema_forecast_validator() -> PrimarySchemaForecastValidator:
    return PrimarySchemaForecastValidator(
        rules=[PrimarySchemaForecastSegmentLengthRule(max_length=255), PrimarySchemaForecastCodePrefixRule(prefix="X"), PrimarySchemaForecastRequiredCodeRule(message="primary schema forecast needs this field")],
    )


class PrimarySchemaForecastStore(Protocol):
    """Keeps primary schema forecasts by code."""

    def find(self, code: str) -> PrimarySchemaForecast | None: ...

    def save(self, item: PrimarySchemaForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimarySchemaForecast]: ...


@dataclass
class MemoryPrimarySchemaForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimarySchemaForecast]
    order: list[str]

    def find(self, code: str) -> PrimarySchemaForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimarySchemaForecast) -> None:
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

    def list(self) -> list[PrimarySchemaForecast]:
        out: list[PrimarySchemaForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_schema_forecast_store() -> PrimarySchemaForecastStore:
    return MemoryPrimarySchemaForecastStore(items={}, order=[])


@dataclass
class CachedPrimarySchemaForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimarySchemaForecastStore
    entries: dict[str, PrimarySchemaForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimarySchemaForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimarySchemaForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimarySchemaForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimarySchemaForecast]:
        return self.inner.list()


def new_cached_primary_schema_forecast_store(
    inner: MemoryPrimarySchemaForecastStore,
    ttl: int,
    clock: Clock,
) -> PrimarySchemaForecastStore:
    return CachedPrimarySchemaForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimarySchemaForecastQuery:
    """Selects primary schema forecasts. Empty fields match all."""

    segment: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimarySchemaForecast) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimarySchemaForecast]) -> list[PrimarySchemaForecast]:
        matched: list[PrimarySchemaForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_schema_forecasts(
    store: PrimarySchemaForecastStore,
    query: PrimarySchemaForecastQuery,
) -> list[PrimarySchemaForecast]:
    return query.apply(store.list())


@dataclass
class PrimarySchemaForecastView:
    """How screens and exports show a primary schema forecast."""

    code: str
    label: str
    updated_at: str
    margin_text: str
    segment_text: str
    threshold: str
    status_label: str


def to_primary_schema_forecast_view(item: PrimarySchemaForecast) -> PrimarySchemaForecastView:
    return PrimarySchemaForecastView(
        code=truncate(item.code, 80),
        label=truncate(item.label, 64),
        updated_at=str(item.updated_at),
        margin_text=format(item.margin, ".2f"),
        segment_text=item.segment,
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_schema_forecast_views(items: list[PrimarySchemaForecast]) -> list[PrimarySchemaForecastView]:
    views: list[PrimarySchemaForecastView] = []
    for item in items:
        views.append(to_primary_schema_forecast_view(item))
    return views


def sum_primary_schema_forecast_view(view: PrimarySchemaForecastView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_margin = float(view.margin_text)
    parsed_threshold = float(view.threshold)
    return float(parsed_updated_at) + parsed_margin + parsed_threshold


@dataclass
class PrimarySchemaForecastManager:
    """Moves primary schema forecasts through their life cycle and keeps a journal of what it did."""

    store: PrimarySchemaForecastStore
    validator: PrimarySchemaForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary schema forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimarySchemaForecastStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary schema forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimarySchemaForecastStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_primary_schema_forecast_manager(
    store: PrimarySchemaForecastStore,
    clock: Clock,
) -> PrimarySchemaForecastManager:
    return PrimarySchemaForecastManager(
        store=store,
        validator=default_primary_schema_forecast_validator(),
        clock=clock,
        journal=[],
    )


def primary_schema_forecast_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_primary_schema_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-schema-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_lenient_schema_quotas_for_forecast(items: list[LenientSchemaQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_schema_forecasts_from_quota(items: list[LenientSchemaQuota]) -> list[PrimarySchemaForecast]:
    out: list[PrimarySchemaForecast] = []
    for item in items:
        derived = new_primary_schema_forecast(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_primary_schema_forecast(item: PrimarySchemaForecast) -> str:
    return normalize_legacy_schema_quota_code(item.code)
