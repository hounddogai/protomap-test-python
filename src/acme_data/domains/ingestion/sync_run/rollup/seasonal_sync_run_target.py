"""Seasonal sync run targets: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.manifests.cursor_manifest import cursor_manifest_bucket
from acme_data.domains.ingestion.cursor.manifests.scheduled_cursor_forecast import ScheduledCursorForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalSyncRunTargetStatus(StrEnum):
    """Where a seasonal sync run target is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalSyncRunTarget:
    """One seasonal sync run target, with what the planners need to act on it."""

    code: str
    label: str
    rate: float
    source: str
    locale: str
    owner_id: str
    contact_email: str
    status: SeasonalSyncRunTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalSyncRunTargetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalSyncRunTargetStatus) -> bool:
        match self.status:
            case SeasonalSyncRunTargetStatus.CREATED:
                match next_:
                    case SeasonalSyncRunTargetStatus.VALIDATED | SeasonalSyncRunTargetStatus.PUBLISHED:
                        return True
                return False
            case SeasonalSyncRunTargetStatus.VALIDATED:
                return next_ == SeasonalSyncRunTargetStatus.PUBLISHED or next_ == SeasonalSyncRunTargetStatus.RETIRED
            case SeasonalSyncRunTargetStatus.PUBLISHED:
                match next_:
                    case SeasonalSyncRunTargetStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalSyncRunTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal sync run target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return self.rate

    def copy(self) -> SeasonalSyncRunTarget:
        return SeasonalSyncRunTarget(
            code=self.code,
            label=self.label,
            rate=self.rate,
            source=self.source,
            locale=self.locale,
            owner_id=self.owner_id,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_seasonal_sync_run_target(code: str, label: str) -> SeasonalSyncRunTarget:
    """Starts a seasonal sync run target in status created."""
    return SeasonalSyncRunTarget(
        code=code,
        label=label,
        rate=0.0,
        source="",
        locale="",
        owner_id="",
        contact_email="",
        status=SeasonalSyncRunTargetStatus.CREATED,
    )


class SeasonalSyncRunTargetRule(Protocol):
    """A rule a seasonal sync run target must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalSyncRunTarget) -> list[str]: ...


@dataclass
class SeasonalSyncRunTargetRequiredLocaleRule:
    message: str

    def check(self, item: SeasonalSyncRunTarget) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalSyncRunTargetCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalSyncRunTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalSyncRunTargetAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: SeasonalSyncRunTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is not allowed"]
        return []


@dataclass
class SeasonalSyncRunTargetLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalSyncRunTarget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalSyncRunTargetSourceLengthRule:
    max_length: int

    def check(self, item: SeasonalSyncRunTarget) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalSyncRunTargetValidator:
    """Runs every rule of a seasonal sync run target."""

    rules: list[SeasonalSyncRunTargetRule]

    def validate(self, item: SeasonalSyncRunTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalSyncRunTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalSyncRunTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_sync_run_target_validator() -> SeasonalSyncRunTargetValidator:
    return SeasonalSyncRunTargetValidator(
        rules=[SeasonalSyncRunTargetRequiredLocaleRule(message="seasonal sync run target needs an entry"), SeasonalSyncRunTargetCodePrefixRule(prefix="Q"), SeasonalSyncRunTargetAllowedContactEmailRule(allowed=["seasonal", "manual", "pending"]), SeasonalSyncRunTargetLabelLengthRule(max_length=3600), SeasonalSyncRunTargetSourceLengthRule(max_length=1000)],
    )


class SeasonalSyncRunTargetStore(Protocol):
    """Keeps seasonal sync run targets by code."""

    def find(self, code: str) -> SeasonalSyncRunTarget | None: ...

    def save(self, item: SeasonalSyncRunTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalSyncRunTarget]: ...


@dataclass
class MemorySeasonalSyncRunTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalSyncRunTarget]
    order: list[str]

    def find(self, code: str) -> SeasonalSyncRunTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalSyncRunTarget) -> None:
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

    def list(self) -> list[SeasonalSyncRunTarget]:
        out: list[SeasonalSyncRunTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_sync_run_target_store() -> SeasonalSyncRunTargetStore:
    return MemorySeasonalSyncRunTargetStore(items={}, order=[])


@dataclass
class CachedSeasonalSyncRunTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalSyncRunTargetStore
    entries: dict[str, SeasonalSyncRunTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalSyncRunTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalSyncRunTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalSyncRunTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalSyncRunTarget]:
        return self.inner.list()


def new_cached_seasonal_sync_run_target_store(
    inner: MemorySeasonalSyncRunTargetStore,
    ttl: int,
    clock: Clock,
) -> SeasonalSyncRunTargetStore:
    return CachedSeasonalSyncRunTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalSyncRunTargetQuery:
    """Selects seasonal sync run targets. Empty fields match all."""

    source: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalSyncRunTarget) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalSyncRunTarget]) -> list[SeasonalSyncRunTarget]:
        matched: list[SeasonalSyncRunTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_sync_run_targets(
    store: SeasonalSyncRunTargetStore,
    query: SeasonalSyncRunTargetQuery,
) -> list[SeasonalSyncRunTarget]:
    return query.apply(store.list())


class SeasonalSyncRunTargetAdjuster(Protocol):
    """One step of the seasonal sync run target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalSyncRunTarget, value: float) -> float: ...


@dataclass
class SeasonalSyncRunTargetRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: SeasonalSyncRunTarget, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class MinimumSeasonalSyncRunTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalSyncRunTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SourceSeasonalSyncRunTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: SeasonalSyncRunTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalSyncRunTargetEngine:
    """Runs the seasonal sync run target steps in order and keeps a trace of each."""

    steps: list[SeasonalSyncRunTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalSyncRunTarget) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalSyncRunTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_sync_run_target_engine() -> SeasonalSyncRunTargetEngine:
    return SeasonalSyncRunTargetEngine(
        steps=[SeasonalSyncRunTargetRateOffsetAdjuster(weight=0.74), MinimumSeasonalSyncRunTargetAdjuster(minimum=11.2), SourceSeasonalSyncRunTargetAdjuster(factors={"retail": 0.83, "west": 0.78})],
        trace=[],
        floor=2.1,
        ceiling=20789.3,
    )


@dataclass
class SeasonalSyncRunTargetReport:
    """Totals of seasonal sync run targets by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_seasonal_sync_run_target_report(
    title: str,
    items: list[SeasonalSyncRunTarget],
    clock: Clock,
) -> SeasonalSyncRunTargetReport:
    groups: dict[str, list[SeasonalSyncRunTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalSyncRunTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SeasonalSyncRunTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_sync_run_target_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_seasonal_sync_run_target_code(code: str) -> str:
    """Puts a seasonal sync run target code in its canonical SSRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSRT-"):
        return clean
    return f"SSRT-{clean.replace(' ', '-')}"


def merge_seasonal_sync_run_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_seasonal_sync_run_target(score: float) -> str:
    """Names the band a seasonal sync run target score falls in."""
    if score < 40.0:
        return "critical"
    if score < 46.1:
        return "ok"
    if score < 56.7:
        return "elevated"
    if score < 88.7:
        return "low"
    return "minimal"


def summarize_scheduled_cursor_forecasts_for_target(items: list[ScheduledCursorForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_seasonal_sync_run_targets_from_forecast(
    items: list[ScheduledCursorForecast],
) -> list[SeasonalSyncRunTarget]:
    out: list[SeasonalSyncRunTarget] = []
    for item in items:
        derived = new_seasonal_sync_run_target(item.code + "-copy", item.label())
        out.append(derived)
    return out


def match_seasonal_sync_run_target(item: SeasonalSyncRunTarget) -> str:
    return cursor_manifest_bucket(item.measured_value())
