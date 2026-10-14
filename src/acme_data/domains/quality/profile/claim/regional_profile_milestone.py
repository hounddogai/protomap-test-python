"""Regional profile milestones: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class RegionalProfileMilestoneStatus(StrEnum):
    """Where a regional profile milestone is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalProfileMilestone:
    """A regional profile milestone. Its code is unique within a tenant."""

    code: str
    label: str
    segment: str
    dataset_id: str
    minimum: float
    visible: bool
    owner_team: str
    status: RegionalProfileMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalProfileMilestoneStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalProfileMilestoneStatus) -> bool:
        match self.status:
            case RegionalProfileMilestoneStatus.IDLE:
                return next_ == RegionalProfileMilestoneStatus.DRAINING
            case RegionalProfileMilestoneStatus.WARMING:
                match next_:
                    case RegionalProfileMilestoneStatus.READY | RegionalProfileMilestoneStatus.STOPPED:
                        return True
                return False
            case RegionalProfileMilestoneStatus.READY:
                match next_:
                    case RegionalProfileMilestoneStatus.DRAINING | RegionalProfileMilestoneStatus.STOPPED:
                        return True
                return False
            case RegionalProfileMilestoneStatus.DRAINING:
                return next_ == RegionalProfileMilestoneStatus.STOPPED
        return False

    def move_to(self, next_: RegionalProfileMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional profile milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return self.minimum

    def copy(self) -> RegionalProfileMilestone:
        return RegionalProfileMilestone(
            code=self.code,
            label=self.label,
            segment=self.segment,
            dataset_id=self.dataset_id,
            minimum=self.minimum,
            visible=self.visible,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_regional_profile_milestone(code: str, label: str) -> RegionalProfileMilestone:
    """Starts a regional profile milestone in status idle."""
    return RegionalProfileMilestone(
        code=code,
        label=label,
        segment="",
        dataset_id="",
        minimum=0.0,
        visible=False,
        owner_team="",
        status=RegionalProfileMilestoneStatus.IDLE,
    )


class RegionalProfileMilestoneRule(Protocol):
    """A rule a regional profile milestone must pass. Check returns its problems, or none."""

    def check(self, item: RegionalProfileMilestone) -> list[str]: ...


@dataclass
class RegionalProfileMilestoneVisibleGuardRule:
    limit: float

    def check(self, item: RegionalProfileMilestone) -> list[str]:
        if item.visible and item.minimum > self.limit:
            return [f"minimum {item.minimum} exceeds {self.limit} while visible"]
        return []


@dataclass
class RegionalProfileMilestoneLabelLengthRule:
    max_length: int

    def check(self, item: RegionalProfileMilestone) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalProfileMilestoneRequiredCodeRule:
    message: str

    def check(self, item: RegionalProfileMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalProfileMilestoneRequiredDatasetIdRule:
    message: str

    def check(self, item: RegionalProfileMilestone) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalProfileMilestoneAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalProfileMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class RegionalProfileMilestoneDatasetIdLengthRule:
    max_length: int

    def check(self, item: RegionalProfileMilestone) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalProfileMilestoneValidator:
    """Runs every rule of a regional profile milestone."""

    rules: list[RegionalProfileMilestoneRule]

    def validate(self, item: RegionalProfileMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalProfileMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalProfileMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_profile_milestone_validator() -> RegionalProfileMilestoneValidator:
    return RegionalProfileMilestoneValidator(
        rules=[RegionalProfileMilestoneVisibleGuardRule(limit=4.9), RegionalProfileMilestoneLabelLengthRule(max_length=255), RegionalProfileMilestoneRequiredCodeRule(message="regional profile milestone needs an entry"), RegionalProfileMilestoneRequiredDatasetIdRule(message="regional profile milestone needs a value"), RegionalProfileMilestoneAllowedCodeRule(allowed=["adaptive", "scheduled", "global"]), RegionalProfileMilestoneDatasetIdLengthRule(max_length=64)],
    )


class RegionalProfileMilestoneStore(Protocol):
    """Keeps regional profile milestones by code."""

    def find(self, code: str) -> RegionalProfileMilestone | None: ...

    def save(self, item: RegionalProfileMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalProfileMilestone]: ...


@dataclass
class MemoryRegionalProfileMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalProfileMilestone]
    order: list[str]

    def find(self, code: str) -> RegionalProfileMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalProfileMilestone) -> None:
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

    def list(self) -> list[RegionalProfileMilestone]:
        out: list[RegionalProfileMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_profile_milestone_store() -> RegionalProfileMilestoneStore:
    return MemoryRegionalProfileMilestoneStore(items={}, order=[])


@dataclass
class CachedRegionalProfileMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalProfileMilestoneStore
    entries: dict[str, RegionalProfileMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalProfileMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalProfileMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalProfileMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalProfileMilestone]:
        return self.inner.list()


def new_cached_regional_profile_milestone_store(
    inner: MemoryRegionalProfileMilestoneStore,
    ttl: int,
    clock: Clock,
) -> RegionalProfileMilestoneStore:
    return CachedRegionalProfileMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalProfileMilestoneQuery:
    """Selects regional profile milestones. Empty fields match all."""

    segment: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalProfileMilestone) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalProfileMilestone]) -> list[RegionalProfileMilestone]:
        matched: list[RegionalProfileMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_profile_milestones(
    store: RegionalProfileMilestoneStore,
    query: RegionalProfileMilestoneQuery,
) -> list[RegionalProfileMilestone]:
    return query.apply(store.list())


@dataclass
class RegionalProfileMilestoneView:
    """How screens and exports show a regional profile milestone."""

    code: str
    label: str
    segment_text: str
    dataset_id_text: str
    minimum: str
    visible: str
    owner_team_text: str
    status_label: str


def to_regional_profile_milestone_view(item: RegionalProfileMilestone) -> RegionalProfileMilestoneView:
    return RegionalProfileMilestoneView(
        code=item.code,
        label=item.label,
        segment_text=truncate(item.segment, 64),
        dataset_id_text=item.dataset_id,
        minimum=format(item.minimum, ".2f"),
        visible=f"{item.visible}",
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_regional_profile_milestone_views(
    items: list[RegionalProfileMilestone],
) -> list[RegionalProfileMilestoneView]:
    views: list[RegionalProfileMilestoneView] = []
    for item in items:
        views.append(to_regional_profile_milestone_view(item))
    return views


def sum_regional_profile_milestone_view(view: RegionalProfileMilestoneView) -> float:
    parsed_minimum = float(view.minimum)
    return parsed_minimum


def regional_profile_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88844.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88844.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_profile_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def normalize_regional_profile_milestone_code(code: str) -> str:
    """Puts a regional profile milestone code in its canonical RPM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RPM-"):
        return clean
    return f"RPM-{clean.replace(' ', '-')}"


def regional_profile_milestone_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
