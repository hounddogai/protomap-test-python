"""Mapping profiles: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.ledger.connector_ledger import ConnectorLedger, connector_ledger_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MappingProfileStatus(StrEnum):
    """Where a mapping profile is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class MappingProfile:
    """A mapping profile as the mapping team keeps it."""

    code: str
    name: str
    watermark: int
    drift: float
    margin: float
    region: str
    status: MappingProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingProfileStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: MappingProfileStatus) -> bool:
        match self.status:
            case MappingProfileStatus.OPEN:
                match next_:
                    case MappingProfileStatus.RESOLVED | MappingProfileStatus.REOPENED:
                        return True
                return False
            case MappingProfileStatus.IN_REVIEW:
                return next_ == MappingProfileStatus.RESOLVED or next_ == MappingProfileStatus.ARCHIVED
            case MappingProfileStatus.RESOLVED:
                return next_ == MappingProfileStatus.ARCHIVED
            case MappingProfileStatus.REOPENED:
                match next_:
                    case MappingProfileStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: MappingProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'mapping profile'} {self.code}"

    def projected_total(self) -> float:
        return round(self.margin - float(self.watermark), 2)

    def copy(self) -> MappingProfile:
        return MappingProfile(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            drift=self.drift,
            margin=self.margin,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_mapping_profile(code: str, name: str) -> MappingProfile:
    """Starts a mapping profile in status open."""
    return MappingProfile(
        code=code,
        name=name,
        watermark=0,
        drift=0.0,
        margin=0.0,
        region="",
        status=MappingProfileStatus.OPEN,
    )


class MappingProfileRule(Protocol):
    """A rule a mapping profile must pass. Check returns its problems, or none."""

    def check(self, item: MappingProfile) -> list[str]: ...


@dataclass
class MappingProfileRegionLengthRule:
    max_length: int

    def check(self, item: MappingProfile) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingProfileMarginRangeRule:
    min: float
    max: float

    def check(self, item: MappingProfile) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MappingProfileAllowedRegionRule:
    allowed: list[str]

    def check(self, item: MappingProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is missing"]
        return []


@dataclass
class MappingProfileWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: MappingProfile) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class MappingProfileValidator:
    """Runs every rule of a mapping profile."""

    rules: list[MappingProfileRule]

    def validate(self, item: MappingProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MappingProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_profile_validator() -> MappingProfileValidator:
    return MappingProfileValidator(
        rules=[MappingProfileRegionLengthRule(max_length=86400), MappingProfileMarginRangeRule(min=4.4, max=869.1), MappingProfileAllowedRegionRule(allowed=[]), MappingProfileWatermarkRangeRule(min=64, max=1000)],
    )


class MappingProfileStore(Protocol):
    """Keeps mapping profiles by code."""

    def find(self, code: str) -> MappingProfile | None: ...

    def save(self, item: MappingProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingProfile]: ...


@dataclass
class MemoryMappingProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingProfile]
    order: list[str]

    def find(self, code: str) -> MappingProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingProfile) -> None:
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

    def list(self) -> list[MappingProfile]:
        out: list[MappingProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_profile_store() -> MappingProfileStore:
    return MemoryMappingProfileStore(items={}, order=[])


@dataclass
class CachedMappingProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingProfileStore
    entries: dict[str, MappingProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingProfile]:
        return self.inner.list()


def new_cached_mapping_profile_store(
    inner: MemoryMappingProfileStore,
    ttl: int,
    clock: Clock,
) -> MappingProfileStore:
    return CachedMappingProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingProfileQuery:
    """Selects mapping profiles. Empty fields match all."""

    region: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: MappingProfile) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingProfile]) -> list[MappingProfile]:
        matched: list[MappingProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_profiles(store: MappingProfileStore, query: MappingProfileQuery) -> list[MappingProfile]:
    return query.apply(store.list())


class MappingProfileFactor(Protocol):
    """One step of the mapping profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingProfile, value: float) -> float: ...


@dataclass
class PercentMappingProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MappingProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredMappingProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MappingProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumMappingProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MappingProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingMappingProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MappingProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedMappingProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MappingProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionMappingProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: MappingProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MappingProfileEngine:
    """Runs the mapping profile steps in order and keeps a trace of each."""

    steps: list[MappingProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: MappingProfile) -> float:
        current = item.projected_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MappingProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_mapping_profile_engine(flags: Registry) -> MappingProfileEngine:
    return MappingProfileEngine(
        steps=[PercentMappingProfileAdjuster(percent=-14.8), TieredMappingProfileAdjuster(bounds=[483.0, 3207.0, 7139.0, 8370.0], rates=[0.9, 0.87, 1.1, 0.89]), MinimumMappingProfileAdjuster(minimum=12.5), RoundingMappingProfileAdjuster(step=0.25), FlaggedMappingProfileAdjuster(flags=flags, flag="mapping-profile-adaptive", percent=-0.5), RegionMappingProfileAdjuster(factors={"south": 0.81, "east": 1.39})],
        trace=[],
        floor=3.9,
        ceiling=87641.3,
    )


@dataclass
class MappingProfileView:
    """How screens and exports show a mapping profile."""

    code: str
    name: str
    watermark: str
    drift: str
    margin: str
    region: str
    status_label: str


def to_mapping_profile_view(item: MappingProfile) -> MappingProfileView:
    return MappingProfileView(
        code=truncate(item.code, 120),
        name=truncate(item.name, 40),
        watermark=str(item.watermark),
        drift=format(item.drift, ".2f"),
        margin=format(item.margin, ".2f"),
        region=truncate(item.region, 64),
        status_label=f"{item.status}".upper(),
    )


def to_mapping_profile_views(items: list[MappingProfile]) -> list[MappingProfileView]:
    views: list[MappingProfileView] = []
    for item in items:
        views.append(to_mapping_profile_view(item))
    return views


def sum_mapping_profile_view(view: MappingProfileView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_drift = float(view.drift)
    parsed_margin = float(view.margin)
    return float(parsed_watermark) + parsed_drift + parsed_margin


@dataclass
class MappingProfileReport:
    """Totals of mapping profiles by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_mapping_profile_report(title: str, items: list[MappingProfile], clock: Clock) -> MappingProfileReport:
    groups: dict[str, list[MappingProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MappingProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return MappingProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_mapping_profile_code(code: str) -> str:
    """Puts a mapping profile code in its canonical MP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MP-"):
        return clean
    return f"MP-{clean.replace(' ', '-')}"


def mapping_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_mapping_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("mapping-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_mapping_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_connector_ledgers_for_profile(items: list[ConnectorLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_mapping_profiles_from_ledger(items: list[ConnectorLedger]) -> list[MappingProfile]:
    out: list[MappingProfile] = []
    for item in items:
        derived = new_mapping_profile(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_mapping_profile(item: MappingProfile) -> float:
    return connector_ledger_weight(5, True)
