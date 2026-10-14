"""Profile mappings: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.claim.expectation_claim import (
    ExpectationClaim,
    normalize_expectation_claim_code,
)
from acme_data.domains.quality.incident.profile.incident_notice import IncidentNotice
from acme_data.domains.quality.incident.profile.incident_profile import classify_incident_profile
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ProfileMappingStatus(StrEnum):
    """Where a profile mapping is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ProfileMapping:
    """One profile mapping, with what the planners need to act on it."""

    code: str
    title: str
    sample_rate: float
    external_ref: str
    name: str
    status: ProfileMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileMappingStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ProfileMappingStatus) -> bool:
        match self.status:
            case ProfileMappingStatus.NEW:
                return next_ == ProfileMappingStatus.QUEUED or next_ == ProfileMappingStatus.FAILED
            case ProfileMappingStatus.QUEUED:
                match next_:
                    case ProfileMappingStatus.DONE | ProfileMappingStatus.FAILED:
                        return True
                return False
            case ProfileMappingStatus.RUNNING:
                return next_ == ProfileMappingStatus.FAILED
            case ProfileMappingStatus.DONE:
                return next_ == ProfileMappingStatus.FAILED
        return False

    def move_to(self, next_: ProfileMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> ProfileMapping:
        return ProfileMapping(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            external_ref=self.external_ref,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_profile_mapping(code: str, title: str) -> ProfileMapping:
    """Starts a profile mapping in status new."""
    return ProfileMapping(
        code=code,
        title=title,
        sample_rate=0.0,
        external_ref="",
        name="",
        status=ProfileMappingStatus.NEW,
    )


class ProfileMappingRule(Protocol):
    """A rule a profile mapping must pass. Check returns its problems, or none."""

    def check(self, item: ProfileMapping) -> list[str]: ...


@dataclass
class ProfileMappingCodePrefixRule:
    prefix: str

    def check(self, item: ProfileMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ProfileMappingCodeLengthRule:
    max_length: int

    def check(self, item: ProfileMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileMappingNameLengthRule:
    max_length: int

    def check(self, item: ProfileMapping) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileMappingSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ProfileMapping) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ProfileMappingValidator:
    """Runs every rule of a profile mapping."""

    rules: list[ProfileMappingRule]

    def validate(self, item: ProfileMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ProfileMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_mapping_validator() -> ProfileMappingValidator:
    return ProfileMappingValidator(
        rules=[ProfileMappingCodePrefixRule(prefix="ACM"), ProfileMappingCodeLengthRule(max_length=64), ProfileMappingNameLengthRule(max_length=3600), ProfileMappingSampleRateRangeRule(min=1.8, max=4678.5)],
    )


class ProfileMappingStore(Protocol):
    """Keeps profile mappings by code."""

    def find(self, code: str) -> ProfileMapping | None: ...

    def save(self, item: ProfileMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileMapping]: ...


@dataclass
class MemoryProfileMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileMapping]
    order: list[str]

    def find(self, code: str) -> ProfileMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileMapping) -> None:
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

    def list(self) -> list[ProfileMapping]:
        out: list[ProfileMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_mapping_store() -> ProfileMappingStore:
    return MemoryProfileMappingStore(items={}, order=[])


@dataclass
class CachedProfileMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileMappingStore
    entries: dict[str, ProfileMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileMapping]:
        return self.inner.list()


def new_cached_profile_mapping_store(
    inner: MemoryProfileMappingStore,
    ttl: int,
    clock: Clock,
) -> ProfileMappingStore:
    return CachedProfileMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileMappingQuery:
    """Selects profile mappings. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileMapping]) -> list[ProfileMapping]:
        matched: list[ProfileMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_mappings(store: ProfileMappingStore, query: ProfileMappingQuery) -> list[ProfileMapping]:
    return query.apply(store.list())


class ProfileMappingFactor(Protocol):
    """One step of the profile mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileMapping, value: float) -> float: ...


@dataclass
class TieredProfileMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ProfileMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedProfileMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ProfileMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapProfileMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ProfileMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentProfileMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ProfileMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ProfileMappingEngine:
    """Runs the profile mapping steps in order and keeps a trace of each."""

    steps: list[ProfileMappingFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ProfileMapping) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ProfileMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_profile_mapping_engine(flags: Registry) -> ProfileMappingEngine:
    return ProfileMappingEngine(
        steps=[TieredProfileMappingAdjuster(bounds=[3238.0, 6060.0, 6749.0, 9939.0], rates=[0.93, 0.91, 0.95, 0.99]), FlaggedProfileMappingAdjuster(flags=flags, flag="profile-mapping-rolling", percent=1.6), CapProfileMappingAdjuster(cap=8905.0), PercentProfileMappingAdjuster(percent=-17.3)],
        trace=[],
        floor=3.4,
        ceiling=2049.1,
    )


@dataclass
class ProfileMappingReport:
    """Totals of profile mappings by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_profile_mapping_report(title: str, items: list[ProfileMapping], clock: Clock) -> ProfileMappingReport:
    groups: dict[str, list[ProfileMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ProfileMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ProfileMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ProfileMappingManager:
    """Moves profile mappings through their life cycle and keeps a journal of what it did."""

    store: ProfileMappingStore
    validator: ProfileMappingValidator
    clock: Clock
    journal: list[str]
    engine: ProfileMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfileMappingStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfileMappingStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile mapping {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_profile_mapping_manager(store: ProfileMappingStore, clock: Clock, flags: Registry) -> ProfileMappingManager:
    return ProfileMappingManager(
        store=store,
        validator=default_profile_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_profile_mapping_engine(flags),
    )


def classify_profile_mapping(score: float) -> str:
    """Names the band a profile mapping score falls in."""
    if score < 57.8:
        return "medium"
    if score < 93.9:
        return "minimal"
    return "watch"


def merge_profile_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def profile_mapping_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_expectation_claims_for_mapping(items: list[ExpectationClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_profile_mappings_from_claim(items: list[ExpectationClaim]) -> list[ProfileMapping]:
    out: list[ProfileMapping] = []
    for item in items:
        derived = new_profile_mapping(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_profile_mapping(item: ProfileMapping) -> str:
    return normalize_expectation_claim_code(item.code)


def summarize_incident_notices_for_mapping(items: list[IncidentNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_profile_mappings_from_notice(items: list[IncidentNotice]) -> list[ProfileMapping]:
    out: list[ProfileMapping] = []
    for item in items:
        derived = new_profile_mapping(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_profile_mapping(item: ProfileMapping) -> str:
    return classify_incident_profile(item.measured_value())
