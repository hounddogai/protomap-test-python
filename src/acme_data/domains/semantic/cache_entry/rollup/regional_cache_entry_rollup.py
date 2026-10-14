"""Regional cache entry rollups: the record, its validation rules, stores, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.template.lenient_measure_policy import classify_lenient_measure_policy
from acme_data.domains.semantic.measure.template.lenient_measure_template import LenientMeasureTemplate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalCacheEntryRollupStatus(StrEnum):
    """Where a regional cache entry rollup is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalCacheEntryRollup:
    """The record of a regional cache entry rollup and its current status."""

    code: str
    label: str
    channel: str
    region: str
    model_id: str
    limit: int
    weight: float
    batch_size: int
    approved: bool
    status: RegionalCacheEntryRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCacheEntryRollupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalCacheEntryRollupStatus) -> bool:
        match self.status:
            case RegionalCacheEntryRollupStatus.OPEN:
                match next_:
                    case RegionalCacheEntryRollupStatus.IN_REVIEW | RegionalCacheEntryRollupStatus.REOPENED:
                        return True
                return False
            case RegionalCacheEntryRollupStatus.IN_REVIEW:
                return next_ == RegionalCacheEntryRollupStatus.RESOLVED
            case RegionalCacheEntryRollupStatus.RESOLVED:
                return next_ == RegionalCacheEntryRollupStatus.ARCHIVED
            case RegionalCacheEntryRollupStatus.REOPENED:
                match next_:
                    case RegionalCacheEntryRollupStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalCacheEntryRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional cache entry rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional cache entry rollup'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.weight - float(self.limit), 2)

    def copy(self) -> RegionalCacheEntryRollup:
        return RegionalCacheEntryRollup(
            code=self.code,
            label=self.label,
            channel=self.channel,
            region=self.region,
            model_id=self.model_id,
            limit=self.limit,
            weight=self.weight,
            batch_size=self.batch_size,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_regional_cache_entry_rollup(code: str, label: str) -> RegionalCacheEntryRollup:
    """Starts a regional cache entry rollup in status open."""
    return RegionalCacheEntryRollup(
        code=code,
        label=label,
        channel="",
        region="",
        model_id="",
        limit=0,
        weight=0.0,
        batch_size=0,
        approved=False,
        status=RegionalCacheEntryRollupStatus.OPEN,
    )


class RegionalCacheEntryRollupRule(Protocol):
    """A rule a regional cache entry rollup must pass. Check returns its problems, or none."""

    def check(self, item: RegionalCacheEntryRollup) -> list[str]: ...


@dataclass
class RegionalCacheEntryRollupLabelLengthRule:
    max_length: int

    def check(self, item: RegionalCacheEntryRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCacheEntryRollupLimitRangeRule:
    min: int
    max: int

    def check(self, item: RegionalCacheEntryRollup) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalCacheEntryRollupRequiredCodeRule:
    message: str

    def check(self, item: RegionalCacheEntryRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCacheEntryRollupRegionLengthRule:
    max_length: int

    def check(self, item: RegionalCacheEntryRollup) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCacheEntryRollupValidator:
    """Runs every rule of a regional cache entry rollup."""

    rules: list[RegionalCacheEntryRollupRule]

    def validate(self, item: RegionalCacheEntryRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalCacheEntryRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalCacheEntryRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_cache_entry_rollup_validator() -> RegionalCacheEntryRollupValidator:
    return RegionalCacheEntryRollupValidator(
        rules=[RegionalCacheEntryRollupLabelLengthRule(max_length=1000), RegionalCacheEntryRollupLimitRangeRule(min=255, max=1000), RegionalCacheEntryRollupRequiredCodeRule(message="regional cache entry rollup needs this field"), RegionalCacheEntryRollupRegionLengthRule(max_length=16)],
    )


class RegionalCacheEntryRollupStore(Protocol):
    """Keeps regional cache entry rollups by code."""

    def find(self, code: str) -> RegionalCacheEntryRollup | None: ...

    def save(self, item: RegionalCacheEntryRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalCacheEntryRollup]: ...


@dataclass
class MemoryRegionalCacheEntryRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalCacheEntryRollup]
    order: list[str]

    def find(self, code: str) -> RegionalCacheEntryRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalCacheEntryRollup) -> None:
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

    def list(self) -> list[RegionalCacheEntryRollup]:
        out: list[RegionalCacheEntryRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_cache_entry_rollup_store() -> RegionalCacheEntryRollupStore:
    return MemoryRegionalCacheEntryRollupStore(items={}, order=[])


@dataclass
class CachedRegionalCacheEntryRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalCacheEntryRollupStore
    entries: dict[str, RegionalCacheEntryRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalCacheEntryRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalCacheEntryRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalCacheEntryRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalCacheEntryRollup]:
        return self.inner.list()


def new_cached_regional_cache_entry_rollup_store(
    inner: MemoryRegionalCacheEntryRollupStore,
    ttl: int,
    clock: Clock,
) -> RegionalCacheEntryRollupStore:
    return CachedRegionalCacheEntryRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalCacheEntryRollupQuery:
    """Selects regional cache entry rollups. Empty fields match all."""

    channel: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalCacheEntryRollup) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalCacheEntryRollup]) -> list[RegionalCacheEntryRollup]:
        matched: list[RegionalCacheEntryRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_cache_entry_rollups(
    store: RegionalCacheEntryRollupStore,
    query: RegionalCacheEntryRollupQuery,
) -> list[RegionalCacheEntryRollup]:
    return query.apply(store.list())


@dataclass
class RegionalCacheEntryRollupView:
    """How screens and exports show a regional cache entry rollup."""

    code_text: str
    label: str
    channel: str
    region_text: str
    model_id_text: str
    limit: str
    weight: str
    batch_size: str
    approved_text: str
    status_label: str


def to_regional_cache_entry_rollup_view(item: RegionalCacheEntryRollup) -> RegionalCacheEntryRollupView:
    return RegionalCacheEntryRollupView(
        code_text=truncate(item.code, 40),
        label=item.label,
        channel=truncate(item.channel, 80),
        region_text=item.region,
        model_id_text=truncate(item.model_id, 40),
        limit=str(item.limit),
        weight=format(item.weight, ".2f"),
        batch_size=str(item.batch_size),
        approved_text=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_regional_cache_entry_rollup_views(
    items: list[RegionalCacheEntryRollup],
) -> list[RegionalCacheEntryRollupView]:
    views: list[RegionalCacheEntryRollupView] = []
    for item in items:
        views.append(to_regional_cache_entry_rollup_view(item))
    return views


def sum_regional_cache_entry_rollup_view(view: RegionalCacheEntryRollupView) -> float:
    parsed_limit = int(view.limit)
    parsed_weight = float(view.weight)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_limit) + parsed_weight + float(parsed_batch_size)


@dataclass
class RegionalCacheEntryRollupReport:
    """Totals of regional cache entry rollups by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_regional_cache_entry_rollup_report(
    title: str,
    items: list[RegionalCacheEntryRollup],
    clock: Clock,
) -> RegionalCacheEntryRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return RegionalCacheEntryRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_regional_cache_entry_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-cache-entry-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_cache_entry_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60412.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60412.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_cache_entry_rollup_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def regional_cache_entry_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def summarize_lenient_measure_templates_for_rollup(items: list[LenientMeasureTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_regional_cache_entry_rollups_from_template(
    items: list[LenientMeasureTemplate],
) -> list[RegionalCacheEntryRollup]:
    out: list[RegionalCacheEntryRollup] = []
    for item in items:
        derived = new_regional_cache_entry_rollup(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def apply_regional_cache_entry_rollup(item: RegionalCacheEntryRollup) -> str:
    return classify_lenient_measure_policy(item.projected_volume())
