"""Sync run forecasts: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.entry.mapping_rule import MappingRule, normalize_mapping_rule_code
from acme_data.domains.ingestion.sync_run.segment.sync_run_agreement import SyncRunAgreement
from acme_data.domains.ingestion.sync_run.segment.sync_run_bundle import sync_run_bundle_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class SyncRunForecastStatus(StrEnum):
    """Where a sync run forecast is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SyncRunForecast:
    """A sync run forecast. Its code is unique within a tenant."""

    code: str
    title: str
    locale: str
    batch_size: int
    approved: bool
    channel: str
    null_ratio: float
    summary: str
    sequence: int
    margin: float
    external_ref: str
    status: SyncRunForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunForecastStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SyncRunForecastStatus) -> bool:
        match self.status:
            case SyncRunForecastStatus.OPEN:
                return next_ == SyncRunForecastStatus.RESOLVED or next_ == SyncRunForecastStatus.ARCHIVED
            case SyncRunForecastStatus.IN_REVIEW:
                match next_:
                    case SyncRunForecastStatus.REOPENED:
                        return True
                return False
            case SyncRunForecastStatus.RESOLVED:
                return next_ == SyncRunForecastStatus.ARCHIVED
            case SyncRunForecastStatus.REOPENED:
                match next_:
                    case SyncRunForecastStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SyncRunForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'sync run forecast'} {self.code}"

    def net_total(self) -> float:
        return round(self.margin * self.null_ratio, 2)

    def copy(self) -> SyncRunForecast:
        return SyncRunForecast(
            code=self.code,
            title=self.title,
            locale=self.locale,
            batch_size=self.batch_size,
            approved=self.approved,
            channel=self.channel,
            null_ratio=self.null_ratio,
            summary=self.summary,
            sequence=self.sequence,
            margin=self.margin,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_sync_run_forecast(code: str, title: str) -> SyncRunForecast:
    """Starts a sync run forecast in status open."""
    return SyncRunForecast(
        code=code,
        title=title,
        locale="",
        batch_size=0,
        approved=False,
        channel="",
        null_ratio=0.0,
        summary="",
        sequence=0,
        margin=0.0,
        external_ref="",
        status=SyncRunForecastStatus.OPEN,
    )


class SyncRunForecastRule(Protocol):
    """A rule a sync run forecast must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunForecast) -> list[str]: ...


@dataclass
class SyncRunForecastRequiredTitleRule:
    message: str

    def check(self, item: SyncRunForecast) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunForecastNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: SyncRunForecast) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class SyncRunForecastSequenceRangeRule:
    min: int
    max: int

    def check(self, item: SyncRunForecast) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class SyncRunForecastApprovedGuardRule:
    limit: int

    def check(self, item: SyncRunForecast) -> list[str]:
        if item.approved and item.batch_size > self.limit:
            return [f"batch size {item.batch_size} exceeds {self.limit} while approved"]
        return []


@dataclass
class SyncRunForecastRequiredChannelRule:
    message: str

    def check(self, item: SyncRunForecast) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunForecastValidator:
    """Runs every rule of a sync run forecast."""

    rules: list[SyncRunForecastRule]

    def validate(self, item: SyncRunForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SyncRunForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_forecast_validator() -> SyncRunForecastValidator:
    return SyncRunForecastValidator(
        rules=[SyncRunForecastRequiredTitleRule(message="sync run forecast needs this field"), SyncRunForecastNullRatioRangeRule(min=4.8, max=4338.8), SyncRunForecastSequenceRangeRule(min=16, max=16), SyncRunForecastApprovedGuardRule(limit=1000), SyncRunForecastRequiredChannelRule(message="sync run forecast needs a value")],
    )


class SyncRunForecastStore(Protocol):
    """Keeps sync run forecasts by code."""

    def find(self, code: str) -> SyncRunForecast | None: ...

    def save(self, item: SyncRunForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunForecast]: ...


@dataclass
class MemorySyncRunForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunForecast]
    order: list[str]

    def find(self, code: str) -> SyncRunForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunForecast) -> None:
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

    def list(self) -> list[SyncRunForecast]:
        out: list[SyncRunForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_forecast_store() -> SyncRunForecastStore:
    return MemorySyncRunForecastStore(items={}, order=[])


@dataclass
class CachedSyncRunForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunForecastStore
    entries: dict[str, SyncRunForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunForecast]:
        return self.inner.list()


def new_cached_sync_run_forecast_store(
    inner: MemorySyncRunForecastStore,
    ttl: int,
    clock: Clock,
) -> SyncRunForecastStore:
    return CachedSyncRunForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunForecastQuery:
    """Selects sync run forecasts. Empty fields match all."""

    locale: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunForecast) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunForecast]) -> list[SyncRunForecast]:
        matched: list[SyncRunForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_forecasts(store: SyncRunForecastStore, query: SyncRunForecastQuery) -> list[SyncRunForecast]:
    return query.apply(store.list())


@dataclass
class SyncRunForecastWorkflow:
    """Moves sync run forecasts through their life cycle and keeps a journal of what it did."""

    store: SyncRunForecastStore
    validator: SyncRunForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(SyncRunForecastStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SyncRunForecastStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_sync_run_forecast_workflow(store: SyncRunForecastStore, clock: Clock) -> SyncRunForecastWorkflow:
    return SyncRunForecastWorkflow(
        store=store,
        validator=default_sync_run_forecast_validator(),
        clock=clock,
        journal=[],
    )


def merge_sync_run_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def sync_run_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75923.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75923.0:
            break
        spent += amount
        accepted += 1
    return accepted


def sync_run_forecast_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_sync_run_agreements_for_forecast(items: list[SyncRunAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_sync_run_forecasts_from_agreement(items: list[SyncRunAgreement]) -> list[SyncRunForecast]:
    out: list[SyncRunForecast] = []
    for item in items:
        derived = new_sync_run_forecast(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_sync_run_forecast(item: SyncRunForecast) -> str:
    return sync_run_bundle_bucket(item.net_total())


def summarize_mapping_rules_for_forecast(items: list[MappingRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_sync_run_forecasts_from_rule(items: list[MappingRule]) -> list[SyncRunForecast]:
    out: list[SyncRunForecast] = []
    for item in items:
        derived = new_sync_run_forecast(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_sync_run_forecast(item: SyncRunForecast) -> str:
    return normalize_mapping_rule_code(item.code)
