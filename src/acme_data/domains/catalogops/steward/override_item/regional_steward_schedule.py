"""Regional steward schedules: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.entry.certification_claim import (
    CertificationClaim,
    normalize_certification_claim_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class RegionalStewardScheduleStatus(StrEnum):
    """Where a regional steward schedule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalStewardSchedule:
    """One regional steward schedule, with what the planners need to act on it."""

    code: str
    title: str
    feature_name: str
    label: str
    retries: int
    watermark: int
    status: RegionalStewardScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalStewardScheduleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalStewardScheduleStatus) -> bool:
        match self.status:
            case RegionalStewardScheduleStatus.PLANNED:
                match next_:
                    case RegionalStewardScheduleStatus.COMPLETED | RegionalStewardScheduleStatus.CANCELLED:
                        return True
                return False
            case RegionalStewardScheduleStatus.SCHEDULED:
                match next_:
                    case RegionalStewardScheduleStatus.IN_PROGRESS | RegionalStewardScheduleStatus.COMPLETED:
                        return True
                return False
            case RegionalStewardScheduleStatus.IN_PROGRESS:
                match next_:
                    case RegionalStewardScheduleStatus.COMPLETED:
                        return True
                return False
            case RegionalStewardScheduleStatus.COMPLETED:
                return next_ == RegionalStewardScheduleStatus.CANCELLED
        return False

    def move_to(self, next_: RegionalStewardScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional steward schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_volume(self) -> float:
        return round(float(self.watermark) + float(self.retries), 2)

    def copy(self) -> RegionalStewardSchedule:
        return RegionalStewardSchedule(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            label=self.label,
            retries=self.retries,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_steward_schedule(code: str, title: str) -> RegionalStewardSchedule:
    """Starts a regional steward schedule in status planned."""
    return RegionalStewardSchedule(
        code=code,
        title=title,
        feature_name="",
        label="",
        retries=0,
        watermark=0,
        status=RegionalStewardScheduleStatus.PLANNED,
    )


class RegionalStewardScheduleRule(Protocol):
    """A rule a regional steward schedule must pass. Check returns its problems, or none."""

    def check(self, item: RegionalStewardSchedule) -> list[str]: ...


@dataclass
class RegionalStewardScheduleTitleLengthRule:
    max_length: int

    def check(self, item: RegionalStewardSchedule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalStewardScheduleLabelLengthRule:
    max_length: int

    def check(self, item: RegionalStewardSchedule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalStewardScheduleRequiredFeatureNameRule:
    message: str

    def check(self, item: RegionalStewardSchedule) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalStewardScheduleRetriesRangeRule:
    min: int
    max: int

    def check(self, item: RegionalStewardSchedule) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalStewardScheduleValidator:
    """Runs every rule of a regional steward schedule."""

    rules: list[RegionalStewardScheduleRule]

    def validate(self, item: RegionalStewardSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalStewardSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalStewardSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_steward_schedule_validator() -> RegionalStewardScheduleValidator:
    return RegionalStewardScheduleValidator(
        rules=[RegionalStewardScheduleTitleLengthRule(max_length=1000), RegionalStewardScheduleLabelLengthRule(max_length=80), RegionalStewardScheduleRequiredFeatureNameRule(message="regional steward schedule needs an entry"), RegionalStewardScheduleRetriesRangeRule(min=86400, max=86400)],
    )


class RegionalStewardScheduleStore(Protocol):
    """Keeps regional steward schedules by code."""

    def find(self, code: str) -> RegionalStewardSchedule | None: ...

    def save(self, item: RegionalStewardSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalStewardSchedule]: ...


@dataclass
class MemoryRegionalStewardScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalStewardSchedule]
    order: list[str]

    def find(self, code: str) -> RegionalStewardSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalStewardSchedule) -> None:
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

    def list(self) -> list[RegionalStewardSchedule]:
        out: list[RegionalStewardSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_steward_schedule_store() -> RegionalStewardScheduleStore:
    return MemoryRegionalStewardScheduleStore(items={}, order=[])


@dataclass
class CachedRegionalStewardScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalStewardScheduleStore
    entries: dict[str, RegionalStewardSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalStewardSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalStewardSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalStewardSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalStewardSchedule]:
        return self.inner.list()


def new_cached_regional_steward_schedule_store(
    inner: MemoryRegionalStewardScheduleStore,
    ttl: int,
    clock: Clock,
) -> RegionalStewardScheduleStore:
    return CachedRegionalStewardScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalStewardScheduleQuery:
    """Selects regional steward schedules. Empty fields match all."""

    title: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalStewardSchedule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalStewardSchedule]) -> list[RegionalStewardSchedule]:
        matched: list[RegionalStewardSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_steward_schedules(
    store: RegionalStewardScheduleStore,
    query: RegionalStewardScheduleQuery,
) -> list[RegionalStewardSchedule]:
    return query.apply(store.list())


@dataclass
class RegionalStewardScheduleView:
    """How screens and exports show a regional steward schedule."""

    code: str
    title: str
    feature_name_text: str
    label: str
    retries: str
    watermark: str
    status_label: str


def to_regional_steward_schedule_view(item: RegionalStewardSchedule) -> RegionalStewardScheduleView:
    return RegionalStewardScheduleView(
        code=truncate(item.code, 120),
        title=truncate(item.title, 40),
        feature_name_text=truncate(item.feature_name, 80),
        label=item.label,
        retries=str(item.retries),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_regional_steward_schedule_views(items: list[RegionalStewardSchedule]) -> list[RegionalStewardScheduleView]:
    views: list[RegionalStewardScheduleView] = []
    for item in items:
        views.append(to_regional_steward_schedule_view(item))
    return views


def sum_regional_steward_schedule_view(view: RegionalStewardScheduleView) -> float:
    parsed_retries = int(view.retries)
    parsed_watermark = int(view.watermark)
    return float(parsed_retries) + float(parsed_watermark)


def normalize_regional_steward_schedule_code(code: str) -> str:
    """Puts a regional steward schedule code in its canonical RSS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSS-"):
        return clean
    return f"RSS-{clean.replace(' ', '-')}"


def classify_regional_steward_schedule(score: float) -> str:
    """Names the band a regional steward schedule score falls in."""
    if score < 27.3:
        return "ok"
    if score < 28.9:
        return "high"
    if score < 72.6:
        return "watch"
    if score < 90.7:
        return "elevated"
    return "medium"


def summarize_certification_claims_for_schedule(items: list[CertificationClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_regional_steward_schedules_from_claim(items: list[CertificationClaim]) -> list[RegionalStewardSchedule]:
    out: list[RegionalStewardSchedule] = []
    for item in items:
        derived = new_regional_steward_schedule(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_regional_steward_schedule(item: RegionalStewardSchedule) -> str:
    return normalize_certification_claim_code(item.code)
