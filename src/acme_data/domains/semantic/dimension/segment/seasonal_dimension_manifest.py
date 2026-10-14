"""Seasonal dimension manifests: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.view_override.legacy_view_override import LegacyViewOverride
from acme_data.domains.semantic.view.view_override.weighted_view_group import normalize_weighted_view_group_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalDimensionManifestStatus(StrEnum):
    """Where a seasonal dimension manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalDimensionManifest:
    """A seasonal dimension manifest. Its code is unique within a tenant."""

    code: str
    name: str
    country: str
    cost: float
    bytes_scanned: int
    status: SeasonalDimensionManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalDimensionManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalDimensionManifestStatus) -> bool:
        match self.status:
            case SeasonalDimensionManifestStatus.DRAFT:
                return next_ == SeasonalDimensionManifestStatus.PENDING or next_ == SeasonalDimensionManifestStatus.ACTIVE
            case SeasonalDimensionManifestStatus.PENDING:
                match next_:
                    case SeasonalDimensionManifestStatus.SUSPENDED:
                        return True
                return False
            case SeasonalDimensionManifestStatus.ACTIVE:
                return next_ == SeasonalDimensionManifestStatus.SUSPENDED or next_ == SeasonalDimensionManifestStatus.CLOSED
            case SeasonalDimensionManifestStatus.SUSPENDED:
                return next_ == SeasonalDimensionManifestStatus.CLOSED
        return False

    def move_to(self, next_: SeasonalDimensionManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal dimension manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_value(self) -> float:
        return round(float(self.bytes_scanned) - self.cost, 2)

    def copy(self) -> SeasonalDimensionManifest:
        return SeasonalDimensionManifest(
            code=self.code,
            name=self.name,
            country=self.country,
            cost=self.cost,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_seasonal_dimension_manifest(code: str, name: str) -> SeasonalDimensionManifest:
    """Starts a seasonal dimension manifest in status draft."""
    return SeasonalDimensionManifest(
        code=code,
        name=name,
        country="",
        cost=0.0,
        bytes_scanned=0,
        status=SeasonalDimensionManifestStatus.DRAFT,
    )


class SeasonalDimensionManifestRule(Protocol):
    """A rule a seasonal dimension manifest must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalDimensionManifest) -> list[str]: ...


@dataclass
class SeasonalDimensionManifestNameLengthRule:
    max_length: int

    def check(self, item: SeasonalDimensionManifest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalDimensionManifestRequiredCountryRule:
    message: str

    def check(self, item: SeasonalDimensionManifest) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalDimensionManifestBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalDimensionManifest) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalDimensionManifestRequiredNameRule:
    message: str

    def check(self, item: SeasonalDimensionManifest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalDimensionManifestCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalDimensionManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalDimensionManifestCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalDimensionManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalDimensionManifestValidator:
    """Runs every rule of a seasonal dimension manifest."""

    rules: list[SeasonalDimensionManifestRule]

    def validate(self, item: SeasonalDimensionManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalDimensionManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalDimensionManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_dimension_manifest_validator() -> SeasonalDimensionManifestValidator:
    return SeasonalDimensionManifestValidator(
        rules=[SeasonalDimensionManifestNameLengthRule(max_length=80), SeasonalDimensionManifestRequiredCountryRule(message="seasonal dimension manifest needs an entry"), SeasonalDimensionManifestBytesScannedRangeRule(min=16, max=1000), SeasonalDimensionManifestRequiredNameRule(message="seasonal dimension manifest needs this field"), SeasonalDimensionManifestCodeLengthRule(max_length=80), SeasonalDimensionManifestCodePrefixRule(prefix="OPS")],
    )


class SeasonalDimensionManifestStore(Protocol):
    """Keeps seasonal dimension manifests by code."""

    def find(self, code: str) -> SeasonalDimensionManifest | None: ...

    def save(self, item: SeasonalDimensionManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalDimensionManifest]: ...


@dataclass
class MemorySeasonalDimensionManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalDimensionManifest]
    order: list[str]

    def find(self, code: str) -> SeasonalDimensionManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalDimensionManifest) -> None:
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

    def list(self) -> list[SeasonalDimensionManifest]:
        out: list[SeasonalDimensionManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_dimension_manifest_store() -> SeasonalDimensionManifestStore:
    return MemorySeasonalDimensionManifestStore(items={}, order=[])


@dataclass
class CachedSeasonalDimensionManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalDimensionManifestStore
    entries: dict[str, SeasonalDimensionManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalDimensionManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalDimensionManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalDimensionManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalDimensionManifest]:
        return self.inner.list()


def new_cached_seasonal_dimension_manifest_store(
    inner: MemorySeasonalDimensionManifestStore,
    ttl: int,
    clock: Clock,
) -> SeasonalDimensionManifestStore:
    return CachedSeasonalDimensionManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalDimensionManifestQuery:
    """Selects seasonal dimension manifests. Empty fields match all."""

    country: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalDimensionManifest) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalDimensionManifest]) -> list[SeasonalDimensionManifest]:
        matched: list[SeasonalDimensionManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_dimension_manifests(
    store: SeasonalDimensionManifestStore,
    query: SeasonalDimensionManifestQuery,
) -> list[SeasonalDimensionManifest]:
    return query.apply(store.list())


class SeasonalDimensionManifestAdjuster(Protocol):
    """One step of the seasonal dimension manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalDimensionManifest, value: float) -> float: ...


@dataclass
class SeasonalDimensionManifestBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: SeasonalDimensionManifest, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class CountrySeasonalDimensionManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: SeasonalDimensionManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedSeasonalDimensionManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalDimensionManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalDimensionManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalDimensionManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumSeasonalDimensionManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalDimensionManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalDimensionManifestEngine:
    """Runs the seasonal dimension manifest steps in order and keeps a trace of each."""

    steps: list[SeasonalDimensionManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalDimensionManifest) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalDimensionManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_dimension_manifest_engine(flags: Registry) -> SeasonalDimensionManifestEngine:
    return SeasonalDimensionManifestEngine(
        steps=[SeasonalDimensionManifestBytesScannedOffsetAdjuster(weight=1.29), CountrySeasonalDimensionManifestAdjuster(factors={"east": 1.04, "retail": 1.33}), FlaggedSeasonalDimensionManifestAdjuster(flags=flags, flag="seasonal-dimension-manifest-scheduled", percent=-1.6), TieredSeasonalDimensionManifestAdjuster(bounds=[5609.0, 6427.0], rates=[1.02, 1.19]), MinimumSeasonalDimensionManifestAdjuster(minimum=9.6)],
        trace=[],
        floor=0.4,
        ceiling=43157.2,
    )


@dataclass
class SeasonalDimensionManifestView:
    """How screens and exports show a seasonal dimension manifest."""

    code: str
    name_text: str
    country_text: str
    cost: str
    bytes_scanned: str
    status_label: str


def to_seasonal_dimension_manifest_view(item: SeasonalDimensionManifest) -> SeasonalDimensionManifestView:
    return SeasonalDimensionManifestView(
        code=item.code,
        name_text=item.name,
        country_text=item.country,
        cost=format(item.cost, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_dimension_manifest_views(
    items: list[SeasonalDimensionManifest],
) -> list[SeasonalDimensionManifestView]:
    views: list[SeasonalDimensionManifestView] = []
    for item in items:
        views.append(to_seasonal_dimension_manifest_view(item))
    return views


def sum_seasonal_dimension_manifest_view(view: SeasonalDimensionManifestView) -> float:
    parsed_cost = float(view.cost)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return parsed_cost + float(parsed_bytes_scanned)


@dataclass
class SeasonalDimensionManifestReport:
    """Totals of seasonal dimension manifests by country."""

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


def build_seasonal_dimension_manifest_report(
    title: str,
    items: list[SeasonalDimensionManifest],
    clock: Clock,
) -> SeasonalDimensionManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalDimensionManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_seasonal_dimension_manifest(score: float) -> str:
    """Names the band a seasonal dimension manifest score falls in."""
    if score < 29.8:
        return "ok"
    if score < 34.7:
        return "minimal"
    if score < 83.0:
        return "critical"
    return "medium"


def seasonal_dimension_manifest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def seasonal_dimension_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def seasonal_dimension_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13102.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13102.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_legacy_view_overrides_for_manifest(items: list[LegacyViewOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_seasonal_dimension_manifests_from_override(
    items: list[LegacyViewOverride],
) -> list[SeasonalDimensionManifest]:
    out: list[SeasonalDimensionManifest] = []
    for item in items:
        derived = new_seasonal_dimension_manifest(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_seasonal_dimension_manifest(item: SeasonalDimensionManifest) -> str:
    return normalize_weighted_view_group_code(item.code)
