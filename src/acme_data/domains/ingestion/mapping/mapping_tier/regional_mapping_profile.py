"""Regional mapping profiles: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.quota.adaptive_backfill_template import AdaptiveBackfillTemplate
from acme_data.domains.ingestion.backfill.quota.weighted_backfill_quota import weighted_backfill_quota_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalMappingProfileStatus(StrEnum):
    """Where a regional mapping profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalMappingProfile:
    """A regional mapping profile as the mapping team keeps it."""

    code: str
    name: str
    amount: float
    window_days: int
    starts_at: int
    priority: int
    status: RegionalMappingProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalMappingProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalMappingProfileStatus) -> bool:
        match self.status:
            case RegionalMappingProfileStatus.PROPOSED:
                return next_ == RegionalMappingProfileStatus.REJECTED
            case RegionalMappingProfileStatus.APPROVED:
                return next_ == RegionalMappingProfileStatus.REJECTED or next_ == RegionalMappingProfileStatus.WITHDRAWN
            case RegionalMappingProfileStatus.REJECTED:
                return next_ == RegionalMappingProfileStatus.WITHDRAWN
        return False

    def move_to(self, next_: RegionalMappingProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional mapping profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'regional mapping profile'} {self.code}"

    def net_volume(self) -> float:
        return round(self.amount - float(self.priority), 2)

    def copy(self) -> RegionalMappingProfile:
        return RegionalMappingProfile(
            code=self.code,
            name=self.name,
            amount=self.amount,
            window_days=self.window_days,
            starts_at=self.starts_at,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_mapping_profile(code: str, name: str) -> RegionalMappingProfile:
    """Starts a regional mapping profile in status proposed."""
    return RegionalMappingProfile(
        code=code,
        name=name,
        amount=0.0,
        window_days=0,
        starts_at=0,
        priority=0,
        status=RegionalMappingProfileStatus.PROPOSED,
    )


class RegionalMappingProfileRule(Protocol):
    """A rule a regional mapping profile must pass. Check returns its problems, or none."""

    def check(self, item: RegionalMappingProfile) -> list[str]: ...


@dataclass
class RegionalMappingProfileAmountRangeRule:
    min: float
    max: float

    def check(self, item: RegionalMappingProfile) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class RegionalMappingProfileRequiredCodeRule:
    message: str

    def check(self, item: RegionalMappingProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMappingProfileStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalMappingProfile) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class RegionalMappingProfileRequiredNameRule:
    message: str

    def check(self, item: RegionalMappingProfile) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMappingProfileWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: RegionalMappingProfile) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalMappingProfileCodePrefixRule:
    prefix: str

    def check(self, item: RegionalMappingProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalMappingProfileValidator:
    """Runs every rule of a regional mapping profile."""

    rules: list[RegionalMappingProfileRule]

    def validate(self, item: RegionalMappingProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalMappingProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalMappingProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_mapping_profile_validator() -> RegionalMappingProfileValidator:
    return RegionalMappingProfileValidator(
        rules=[RegionalMappingProfileAmountRangeRule(min=6.0, max=1566.1), RegionalMappingProfileRequiredCodeRule(message="regional mapping profile needs a value"), RegionalMappingProfileStartsAtRangeRule(min=32, max=255), RegionalMappingProfileRequiredNameRule(message="regional mapping profile needs an entry"), RegionalMappingProfileWindowDaysRangeRule(min=64, max=3600), RegionalMappingProfileCodePrefixRule(prefix="REF")],
    )


class RegionalMappingProfileStore(Protocol):
    """Keeps regional mapping profiles by code."""

    def find(self, code: str) -> RegionalMappingProfile | None: ...

    def save(self, item: RegionalMappingProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalMappingProfile]: ...


@dataclass
class MemoryRegionalMappingProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalMappingProfile]
    order: list[str]

    def find(self, code: str) -> RegionalMappingProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalMappingProfile) -> None:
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

    def list(self) -> list[RegionalMappingProfile]:
        out: list[RegionalMappingProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_mapping_profile_store() -> RegionalMappingProfileStore:
    return MemoryRegionalMappingProfileStore(items={}, order=[])


@dataclass
class CachedRegionalMappingProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalMappingProfileStore
    entries: dict[str, RegionalMappingProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalMappingProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalMappingProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalMappingProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalMappingProfile]:
        return self.inner.list()


def new_cached_regional_mapping_profile_store(
    inner: MemoryRegionalMappingProfileStore,
    ttl: int,
    clock: Clock,
) -> RegionalMappingProfileStore:
    return CachedRegionalMappingProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalMappingProfileQuery:
    """Selects regional mapping profiles. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalMappingProfile) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalMappingProfile]) -> list[RegionalMappingProfile]:
        matched: list[RegionalMappingProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_mapping_profiles(
    store: RegionalMappingProfileStore,
    query: RegionalMappingProfileQuery,
) -> list[RegionalMappingProfile]:
    return query.apply(store.list())


class RegionalMappingProfileStep(Protocol):
    """One step of the regional mapping profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalMappingProfile, value: float) -> float: ...


@dataclass
class MinimumRegionalMappingProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalMappingProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRegionalMappingProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalMappingProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalMappingProfileWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: RegionalMappingProfile, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class TieredRegionalMappingProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalMappingProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameRegionalMappingProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RegionalMappingProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRegionalMappingProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalMappingProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalMappingProfileEngine:
    """Runs the regional mapping profile steps in order and keeps a trace of each."""

    steps: list[RegionalMappingProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalMappingProfile) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalMappingProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_mapping_profile_engine() -> RegionalMappingProfileEngine:
    return RegionalMappingProfileEngine(
        steps=[MinimumRegionalMappingProfileAdjuster(minimum=24.7), PercentRegionalMappingProfileAdjuster(percent=19.5), RegionalMappingProfileWindowDaysOffsetAdjuster(weight=0.92), TieredRegionalMappingProfileAdjuster(bounds=[1464.0, 6792.0], rates=[0.99, 0.86]), NameRegionalMappingProfileAdjuster(factors={"west": 1.19}), CapRegionalMappingProfileAdjuster(cap=32338.0)],
        trace=[],
        floor=2.0,
        ceiling=79883.6,
    )


@dataclass
class RegionalMappingProfileView:
    """How screens and exports show a regional mapping profile."""

    code_text: str
    name_text: str
    amount: str
    window_days: str
    starts_at: str
    priority: str
    status_label: str


def to_regional_mapping_profile_view(item: RegionalMappingProfile) -> RegionalMappingProfileView:
    return RegionalMappingProfileView(
        code_text=item.code,
        name_text=item.name,
        amount=format(item.amount, ".2f"),
        window_days=str(item.window_days),
        starts_at=str(item.starts_at),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_regional_mapping_profile_views(items: list[RegionalMappingProfile]) -> list[RegionalMappingProfileView]:
    views: list[RegionalMappingProfileView] = []
    for item in items:
        views.append(to_regional_mapping_profile_view(item))
    return views


def sum_regional_mapping_profile_view(view: RegionalMappingProfileView) -> float:
    parsed_amount = float(view.amount)
    parsed_window_days = int(view.window_days)
    parsed_starts_at = int(view.starts_at)
    return parsed_amount + float(parsed_window_days) + float(parsed_starts_at)


@dataclass
class RegionalMappingProfileReport:
    """Totals of regional mapping profiles by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_regional_mapping_profile_report(
    title: str,
    items: list[RegionalMappingProfile],
    clock: Clock,
) -> RegionalMappingProfileReport:
    groups: dict[str, list[RegionalMappingProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalMappingProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return RegionalMappingProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalMappingProfileService:
    """Moves regional mapping profiles through their life cycle and keeps a journal of what it did."""

    store: RegionalMappingProfileStore
    validator: RegionalMappingProfileValidator
    clock: Clock
    journal: list[str]
    engine: RegionalMappingProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional mapping profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalMappingProfileStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional mapping profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalMappingProfileStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional mapping profile {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_mapping_profile_service(
    store: RegionalMappingProfileStore,
    clock: Clock,
) -> RegionalMappingProfileService:
    return RegionalMappingProfileService(
        store=store,
        validator=default_regional_mapping_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_mapping_profile_engine(),
    )


def merge_regional_mapping_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_mapping_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95910.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95910.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_mapping_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def summarize_adaptive_backfill_templates_for_profile(items: list[AdaptiveBackfillTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_regional_mapping_profiles_from_template(
    items: list[AdaptiveBackfillTemplate],
) -> list[RegionalMappingProfile]:
    out: list[RegionalMappingProfile] = []
    for item in items:
        derived = new_regional_mapping_profile(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def score_regional_mapping_profile(item: RegionalMappingProfile) -> float:
    return weighted_backfill_quota_weight(7, True)
