"""Incident groups: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.threshold.lenient_incident_threshold import (
    classify_lenient_incident_threshold,
)
from acme_data.domains.quality.incident.threshold.weighted_incident_agreement import WeightedIncidentAgreement
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class IncidentGroupStatus(StrEnum):
    """Where a incident group is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class IncidentGroup:
    """The record of a incident group and its current status."""

    code: str
    title: str
    owner_team: str
    starts_at: int
    watermark: int
    dataset_id: str
    job_id: str
    bytes_scanned: int
    status: IncidentGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentGroupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: IncidentGroupStatus) -> bool:
        match self.status:
            case IncidentGroupStatus.PROPOSED:
                return next_ == IncidentGroupStatus.WITHDRAWN
            case IncidentGroupStatus.APPROVED:
                match next_:
                    case IncidentGroupStatus.WITHDRAWN:
                        return True
                return False
            case IncidentGroupStatus.REJECTED:
                return next_ == IncidentGroupStatus.WITHDRAWN
        return False

    def move_to(self, next_: IncidentGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'incident group'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.starts_at) + float(self.bytes_scanned), 2)

    def copy(self) -> IncidentGroup:
        return IncidentGroup(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            starts_at=self.starts_at,
            watermark=self.watermark,
            dataset_id=self.dataset_id,
            job_id=self.job_id,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_incident_group(code: str, title: str) -> IncidentGroup:
    """Starts a incident group in status proposed."""
    return IncidentGroup(
        code=code,
        title=title,
        owner_team="",
        starts_at=0,
        watermark=0,
        dataset_id="",
        job_id="",
        bytes_scanned=0,
        status=IncidentGroupStatus.PROPOSED,
    )


class IncidentGroupRule(Protocol):
    """A rule a incident group must pass. Check returns its problems, or none."""

    def check(self, item: IncidentGroup) -> list[str]: ...


@dataclass
class IncidentGroupWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: IncidentGroup) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class IncidentGroupRequiredDatasetIdRule:
    message: str

    def check(self, item: IncidentGroup) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentGroupCodePrefixRule:
    prefix: str

    def check(self, item: IncidentGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IncidentGroupRequiredCodeRule:
    message: str

    def check(self, item: IncidentGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentGroupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: IncidentGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class IncidentGroupDatasetIdLengthRule:
    max_length: int

    def check(self, item: IncidentGroup) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentGroupValidator:
    """Runs every rule of a incident group."""

    rules: list[IncidentGroupRule]

    def validate(self, item: IncidentGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IncidentGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_group_validator() -> IncidentGroupValidator:
    return IncidentGroupValidator(
        rules=[IncidentGroupWatermarkRangeRule(min=80, max=86400), IncidentGroupRequiredDatasetIdRule(message="incident group needs a value"), IncidentGroupCodePrefixRule(prefix="OPS"), IncidentGroupRequiredCodeRule(message="incident group needs a value"), IncidentGroupAllowedCodeRule(allowed=["strict", "seasonal"]), IncidentGroupDatasetIdLengthRule(max_length=120)],
    )


class IncidentGroupStore(Protocol):
    """Keeps incident groups by code."""

    def find(self, code: str) -> IncidentGroup | None: ...

    def save(self, item: IncidentGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentGroup]: ...


@dataclass
class MemoryIncidentGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentGroup]
    order: list[str]

    def find(self, code: str) -> IncidentGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentGroup) -> None:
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

    def list(self) -> list[IncidentGroup]:
        out: list[IncidentGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_group_store() -> IncidentGroupStore:
    return MemoryIncidentGroupStore(items={}, order=[])


@dataclass
class CachedIncidentGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentGroupStore
    entries: dict[str, IncidentGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentGroup]:
        return self.inner.list()


def new_cached_incident_group_store(inner: MemoryIncidentGroupStore, ttl: int, clock: Clock) -> IncidentGroupStore:
    return CachedIncidentGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentGroupQuery:
    """Selects incident groups. Empty fields match all."""

    owner_team: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentGroup) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentGroup]) -> list[IncidentGroup]:
        matched: list[IncidentGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_groups(store: IncidentGroupStore, query: IncidentGroupQuery) -> list[IncidentGroup]:
    return query.apply(store.list())


class IncidentGroupAdjuster(Protocol):
    """One step of the incident group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentGroup, value: float) -> float: ...


@dataclass
class CapIncidentGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IncidentGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumIncidentGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IncidentGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedIncidentGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingIncidentGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IncidentGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class IncidentGroupEngine:
    """Runs the incident group steps in order and keeps a trace of each."""

    steps: list[IncidentGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: IncidentGroup) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_incident_group_engine(flags: Registry) -> IncidentGroupEngine:
    return IncidentGroupEngine(
        steps=[CapIncidentGroupAdjuster(cap=1461.0), MinimumIncidentGroupAdjuster(minimum=20.1), FlaggedIncidentGroupAdjuster(flags=flags, flag="incident-group-strict", percent=7.3), RoundingIncidentGroupAdjuster(step=1.0)],
        trace=[],
        floor=3.8,
        ceiling=99291.5,
    )


@dataclass
class IncidentGroupView:
    """How screens and exports show a incident group."""

    code: str
    title_text: str
    owner_team: str
    starts_at_text: str
    watermark: str
    dataset_id: str
    job_id: str
    bytes_scanned: str
    status_label: str


def to_incident_group_view(item: IncidentGroup) -> IncidentGroupView:
    return IncidentGroupView(
        code=item.code,
        title_text=truncate(item.title, 40),
        owner_team=item.owner_team,
        starts_at_text=str(item.starts_at),
        watermark=str(item.watermark),
        dataset_id=truncate(item.dataset_id, 120),
        job_id=item.job_id,
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_incident_group_views(items: list[IncidentGroup]) -> list[IncidentGroupView]:
    views: list[IncidentGroupView] = []
    for item in items:
        views.append(to_incident_group_view(item))
    return views


def sum_incident_group_view(view: IncidentGroupView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_watermark = int(view.watermark)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_starts_at) + float(parsed_watermark) + float(parsed_bytes_scanned)


def probe_incident_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("incident-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_incident_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def incident_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_weighted_incident_agreements_for_group(items: list[WeightedIncidentAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_incident_groups_from_agreement(items: list[WeightedIncidentAgreement]) -> list[IncidentGroup]:
    out: list[IncidentGroup] = []
    for item in items:
        derived = new_incident_group(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_incident_group(item: IncidentGroup) -> str:
    return classify_lenient_incident_threshold(item.effective_exposure())
