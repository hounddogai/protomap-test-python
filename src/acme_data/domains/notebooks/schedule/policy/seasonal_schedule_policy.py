"""Seasonal schedule policies: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.summary.cell_run_claim import CellRunClaim
from acme_data.domains.notebooks.cell_run.summary.rolling_cell_run_summary import rolling_cell_run_summary_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class SeasonalSchedulePolicyStatus(StrEnum):
    """Where a seasonal schedule policy is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalSchedulePolicy:
    """A seasonal schedule policy. Its code is unique within a tenant."""

    code: str
    name: str
    phone: str
    timezone: str
    threshold: float
    label: str
    ends_at: int
    checksum: str
    status: SeasonalSchedulePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalSchedulePolicyStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalSchedulePolicyStatus) -> bool:
        match self.status:
            case SeasonalSchedulePolicyStatus.CREATED:
                match next_:
                    case SeasonalSchedulePolicyStatus.VALIDATED | SeasonalSchedulePolicyStatus.RETIRED:
                        return True
                return False
            case SeasonalSchedulePolicyStatus.VALIDATED:
                return next_ == SeasonalSchedulePolicyStatus.RETIRED
            case SeasonalSchedulePolicyStatus.PUBLISHED:
                match next_:
                    case SeasonalSchedulePolicyStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalSchedulePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal schedule policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'seasonal schedule policy'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.threshold - float(self.ends_at), 2)

    def copy(self) -> SeasonalSchedulePolicy:
        return SeasonalSchedulePolicy(
            code=self.code,
            name=self.name,
            phone=self.phone,
            timezone=self.timezone,
            threshold=self.threshold,
            label=self.label,
            ends_at=self.ends_at,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_schedule_policy(code: str, name: str) -> SeasonalSchedulePolicy:
    """Starts a seasonal schedule policy in status created."""
    return SeasonalSchedulePolicy(
        code=code,
        name=name,
        phone="",
        timezone="",
        threshold=0.0,
        label="",
        ends_at=0,
        checksum="",
        status=SeasonalSchedulePolicyStatus.CREATED,
    )


class SeasonalSchedulePolicyRule(Protocol):
    """A rule a seasonal schedule policy must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalSchedulePolicy) -> list[str]: ...


@dataclass
class SeasonalSchedulePolicyNameLengthRule:
    max_length: int

    def check(self, item: SeasonalSchedulePolicy) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalSchedulePolicyPhoneLengthRule:
    max_length: int

    def check(self, item: SeasonalSchedulePolicy) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalSchedulePolicyRequiredCodeRule:
    message: str

    def check(self, item: SeasonalSchedulePolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalSchedulePolicyRequiredNameRule:
    message: str

    def check(self, item: SeasonalSchedulePolicy) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalSchedulePolicyCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalSchedulePolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalSchedulePolicyValidator:
    """Runs every rule of a seasonal schedule policy."""

    rules: list[SeasonalSchedulePolicyRule]

    def validate(self, item: SeasonalSchedulePolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalSchedulePolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalSchedulePolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_schedule_policy_validator() -> SeasonalSchedulePolicyValidator:
    return SeasonalSchedulePolicyValidator(
        rules=[SeasonalSchedulePolicyNameLengthRule(max_length=255), SeasonalSchedulePolicyPhoneLengthRule(max_length=1000), SeasonalSchedulePolicyRequiredCodeRule(message="seasonal schedule policy needs an entry"), SeasonalSchedulePolicyRequiredNameRule(message="seasonal schedule policy needs an entry"), SeasonalSchedulePolicyCodeLengthRule(max_length=120)],
    )


class SeasonalSchedulePolicyStore(Protocol):
    """Keeps seasonal schedule policies by code."""

    def find(self, code: str) -> SeasonalSchedulePolicy | None: ...

    def save(self, item: SeasonalSchedulePolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalSchedulePolicy]: ...


@dataclass
class MemorySeasonalSchedulePolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalSchedulePolicy]
    order: list[str]

    def find(self, code: str) -> SeasonalSchedulePolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalSchedulePolicy) -> None:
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

    def list(self) -> list[SeasonalSchedulePolicy]:
        out: list[SeasonalSchedulePolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_schedule_policy_store() -> SeasonalSchedulePolicyStore:
    return MemorySeasonalSchedulePolicyStore(items={}, order=[])


@dataclass
class CachedSeasonalSchedulePolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalSchedulePolicyStore
    entries: dict[str, SeasonalSchedulePolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalSchedulePolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalSchedulePolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalSchedulePolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalSchedulePolicy]:
        return self.inner.list()


def new_cached_seasonal_schedule_policy_store(
    inner: MemorySeasonalSchedulePolicyStore,
    ttl: int,
    clock: Clock,
) -> SeasonalSchedulePolicyStore:
    return CachedSeasonalSchedulePolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalSchedulePolicyQuery:
    """Selects seasonal schedule policies. Empty fields match all."""

    name: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalSchedulePolicy) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalSchedulePolicy]) -> list[SeasonalSchedulePolicy]:
        matched: list[SeasonalSchedulePolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_schedule_policies(
    store: SeasonalSchedulePolicyStore,
    query: SeasonalSchedulePolicyQuery,
) -> list[SeasonalSchedulePolicy]:
    return query.apply(store.list())


class SeasonalSchedulePolicyAdjuster(Protocol):
    """One step of the seasonal schedule policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalSchedulePolicy, value: float) -> float: ...


@dataclass
class PercentSeasonalSchedulePolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalSchedulePolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameSeasonalSchedulePolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SeasonalSchedulePolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalSchedulePolicyThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: SeasonalSchedulePolicy, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class SeasonalSchedulePolicyEngine:
    """Runs the seasonal schedule policy steps in order and keeps a trace of each."""

    steps: list[SeasonalSchedulePolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalSchedulePolicy) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[SeasonalSchedulePolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_schedule_policy_engine() -> SeasonalSchedulePolicyEngine:
    return SeasonalSchedulePolicyEngine(
        steps=[PercentSeasonalSchedulePolicyAdjuster(percent=24.6), NameSeasonalSchedulePolicyAdjuster(factors={"south": 1.21, "north": 1.22}), SeasonalSchedulePolicyThresholdOffsetAdjuster(weight=0.99)],
        trace=[],
        floor=4.3,
        ceiling=69790.2,
    )


@dataclass
class SeasonalSchedulePolicyView:
    """How screens and exports show a seasonal schedule policy."""

    code_text: str
    name: str
    phone: str
    timezone: str
    threshold: str
    label: str
    ends_at: str
    checksum: str
    status_label: str


def to_seasonal_schedule_policy_view(item: SeasonalSchedulePolicy) -> SeasonalSchedulePolicyView:
    return SeasonalSchedulePolicyView(
        code_text=item.code,
        name=item.name,
        phone=truncate(item.phone, 40),
        timezone=truncate(item.timezone, 80),
        threshold=format(item.threshold, ".2f"),
        label=item.label,
        ends_at=str(item.ends_at),
        checksum=truncate(item.checksum, 40),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_schedule_policy_views(items: list[SeasonalSchedulePolicy]) -> list[SeasonalSchedulePolicyView]:
    views: list[SeasonalSchedulePolicyView] = []
    for item in items:
        views.append(to_seasonal_schedule_policy_view(item))
    return views


def sum_seasonal_schedule_policy_view(view: SeasonalSchedulePolicyView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_ends_at = int(view.ends_at)
    return parsed_threshold + float(parsed_ends_at)


def normalize_seasonal_schedule_policy_code(code: str) -> str:
    """Puts a seasonal schedule policy code in its canonical SSP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSP-"):
        return clean
    return f"SSP-{clean.replace(' ', '-')}"


def classify_seasonal_schedule_policy(score: float) -> str:
    """Names the band a seasonal schedule policy score falls in."""
    if score < 3.6:
        return "watch"
    if score < 32.2:
        return "minimal"
    if score < 99.1:
        return "medium"
    return "elevated"


def summarize_cell_run_claims_for_policy(items: list[CellRunClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_seasonal_schedule_policies_from_claim(items: list[CellRunClaim]) -> list[SeasonalSchedulePolicy]:
    out: list[SeasonalSchedulePolicy] = []
    for item in items:
        derived = new_seasonal_schedule_policy(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_seasonal_schedule_policy(item: SeasonalSchedulePolicy) -> str:
    return rolling_cell_run_summary_bucket(item.effective_volume())
