"""Regional rule set preferences: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.proposal.primary_incident_proposal import (
    PrimaryIncidentProposal,
    classify_primary_incident_proposal,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RegionalRuleSetPreferenceStatus(StrEnum):
    """Where a regional rule set preference is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalRuleSetPreference:
    """A regional rule set preference. Its code is unique within a tenant."""

    code: str
    label: str
    grace_days: int
    bytes_scanned: int
    source: str
    country: str
    threshold: float
    channel: str
    starts_at: int
    status: RegionalRuleSetPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalRuleSetPreferenceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalRuleSetPreferenceStatus) -> bool:
        match self.status:
            case RegionalRuleSetPreferenceStatus.REQUESTED:
                match next_:
                    case RegionalRuleSetPreferenceStatus.GRANTED | RegionalRuleSetPreferenceStatus.REVOKED:
                        return True
                return False
            case RegionalRuleSetPreferenceStatus.GRANTED:
                return next_ == RegionalRuleSetPreferenceStatus.REVOKED
            case RegionalRuleSetPreferenceStatus.REVOKED:
                match next_:
                    case RegionalRuleSetPreferenceStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalRuleSetPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional rule set preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'regional rule set preference'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.threshold - float(self.bytes_scanned), 2)

    def copy(self) -> RegionalRuleSetPreference:
        return RegionalRuleSetPreference(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            bytes_scanned=self.bytes_scanned,
            source=self.source,
            country=self.country,
            threshold=self.threshold,
            channel=self.channel,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_regional_rule_set_preference(code: str, label: str) -> RegionalRuleSetPreference:
    """Starts a regional rule set preference in status requested."""
    return RegionalRuleSetPreference(
        code=code,
        label=label,
        grace_days=0,
        bytes_scanned=0,
        source="",
        country="",
        threshold=0.0,
        channel="",
        starts_at=0,
        status=RegionalRuleSetPreferenceStatus.REQUESTED,
    )


class RegionalRuleSetPreferenceRule(Protocol):
    """A rule a regional rule set preference must pass. Check returns its problems, or none."""

    def check(self, item: RegionalRuleSetPreference) -> list[str]: ...


@dataclass
class RegionalRuleSetPreferenceSourceLengthRule:
    max_length: int

    def check(self, item: RegionalRuleSetPreference) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalRuleSetPreferenceGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: RegionalRuleSetPreference) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class RegionalRuleSetPreferenceRequiredSourceRule:
    message: str

    def check(self, item: RegionalRuleSetPreference) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalRuleSetPreferenceRequiredLabelRule:
    message: str

    def check(self, item: RegionalRuleSetPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalRuleSetPreferenceCountryLengthRule:
    max_length: int

    def check(self, item: RegionalRuleSetPreference) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalRuleSetPreferenceValidator:
    """Runs every rule of a regional rule set preference."""

    rules: list[RegionalRuleSetPreferenceRule]

    def validate(self, item: RegionalRuleSetPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalRuleSetPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalRuleSetPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_rule_set_preference_validator() -> RegionalRuleSetPreferenceValidator:
    return RegionalRuleSetPreferenceValidator(
        rules=[RegionalRuleSetPreferenceSourceLengthRule(max_length=86400), RegionalRuleSetPreferenceGraceDaysRangeRule(min=1000, max=3600), RegionalRuleSetPreferenceRequiredSourceRule(message="regional rule set preference needs a value"), RegionalRuleSetPreferenceRequiredLabelRule(message="regional rule set preference needs an entry"), RegionalRuleSetPreferenceCountryLengthRule(max_length=120)],
    )


class RegionalRuleSetPreferenceStore(Protocol):
    """Keeps regional rule set preferences by code."""

    def find(self, code: str) -> RegionalRuleSetPreference | None: ...

    def save(self, item: RegionalRuleSetPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalRuleSetPreference]: ...


@dataclass
class MemoryRegionalRuleSetPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalRuleSetPreference]
    order: list[str]

    def find(self, code: str) -> RegionalRuleSetPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalRuleSetPreference) -> None:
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

    def list(self) -> list[RegionalRuleSetPreference]:
        out: list[RegionalRuleSetPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_rule_set_preference_store() -> RegionalRuleSetPreferenceStore:
    return MemoryRegionalRuleSetPreferenceStore(items={}, order=[])


@dataclass
class CachedRegionalRuleSetPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalRuleSetPreferenceStore
    entries: dict[str, RegionalRuleSetPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalRuleSetPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalRuleSetPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalRuleSetPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalRuleSetPreference]:
        return self.inner.list()


def new_cached_regional_rule_set_preference_store(
    inner: MemoryRegionalRuleSetPreferenceStore,
    ttl: int,
    clock: Clock,
) -> RegionalRuleSetPreferenceStore:
    return CachedRegionalRuleSetPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalRuleSetPreferenceQuery:
    """Selects regional rule set preferences. Empty fields match all."""

    source: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalRuleSetPreference) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalRuleSetPreference]) -> list[RegionalRuleSetPreference]:
        matched: list[RegionalRuleSetPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_rule_set_preferences(
    store: RegionalRuleSetPreferenceStore,
    query: RegionalRuleSetPreferenceQuery,
) -> list[RegionalRuleSetPreference]:
    return query.apply(store.list())


class RegionalRuleSetPreferenceFactor(Protocol):
    """One step of the regional rule set preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalRuleSetPreference, value: float) -> float: ...


@dataclass
class RoundingRegionalRuleSetPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalRuleSetPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRegionalRuleSetPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalRuleSetPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalRuleSetPreferenceThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: RegionalRuleSetPreference, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class SourceRegionalRuleSetPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: RegionalRuleSetPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRegionalRuleSetPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalRuleSetPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRegionalRuleSetPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalRuleSetPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalRuleSetPreferenceEngine:
    """Runs the regional rule set preference steps in order and keeps a trace of each."""

    steps: list[RegionalRuleSetPreferenceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalRuleSetPreference) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalRuleSetPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_rule_set_preference_engine(flags: Registry) -> RegionalRuleSetPreferenceEngine:
    return RegionalRuleSetPreferenceEngine(
        steps=[RoundingRegionalRuleSetPreferenceAdjuster(step=0.1), FlaggedRegionalRuleSetPreferenceAdjuster(flags=flags, flag="regional-rule-set-preference-default", percent=3.0), RegionalRuleSetPreferenceThresholdOffsetAdjuster(weight=1.8), SourceRegionalRuleSetPreferenceAdjuster(factors={"online": 0.85, "retail": 0.95}), PercentRegionalRuleSetPreferenceAdjuster(percent=22.0), MinimumRegionalRuleSetPreferenceAdjuster(minimum=6.4)],
        trace=[],
        floor=4.2,
        ceiling=91116.9,
    )


@dataclass
class RegionalRuleSetPreferenceView:
    """How screens and exports show a regional rule set preference."""

    code: str
    label: str
    grace_days_text: str
    bytes_scanned: str
    source: str
    country: str
    threshold: str
    channel: str
    starts_at: str
    status_label: str


def to_regional_rule_set_preference_view(item: RegionalRuleSetPreference) -> RegionalRuleSetPreferenceView:
    return RegionalRuleSetPreferenceView(
        code=item.code,
        label=item.label,
        grace_days_text=str(item.grace_days),
        bytes_scanned=str(item.bytes_scanned),
        source=truncate(item.source, 80),
        country=item.country,
        threshold=format(item.threshold, ".2f"),
        channel=truncate(item.channel, 40),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_regional_rule_set_preference_views(
    items: list[RegionalRuleSetPreference],
) -> list[RegionalRuleSetPreferenceView]:
    views: list[RegionalRuleSetPreferenceView] = []
    for item in items:
        views.append(to_regional_rule_set_preference_view(item))
    return views


def sum_regional_rule_set_preference_view(view: RegionalRuleSetPreferenceView) -> float:
    parsed_grace_days = int(view.grace_days_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_threshold = float(view.threshold)
    return float(parsed_grace_days) + float(parsed_bytes_scanned) + parsed_threshold


def merge_regional_rule_set_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_rule_set_preference_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def regional_rule_set_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def normalize_regional_rule_set_preference_code(code: str) -> str:
    """Puts a regional rule set preference code in its canonical RRSP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RRSP-"):
        return clean
    return f"RRSP-{clean.replace(' ', '-')}"


def summarize_primary_incident_proposals_for_preference(items: list[PrimaryIncidentProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_regional_rule_set_preferences_from_proposal(
    items: list[PrimaryIncidentProposal],
) -> list[RegionalRuleSetPreference]:
    out: list[RegionalRuleSetPreference] = []
    for item in items:
        derived = new_regional_rule_set_preference(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def assign_regional_rule_set_preference(item: RegionalRuleSetPreference) -> str:
    return classify_primary_incident_proposal(item.adjusted_total())
