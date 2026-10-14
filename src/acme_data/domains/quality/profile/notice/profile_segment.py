"""Profile segments: the record, its validation rules, stores, reports, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.tiered_run_checkpoint.check_run_claim import normalize_check_run_claim_code
from acme_data.domains.quality.check_run.tiered_run_checkpoint.scheduled_check_run_plan import ScheduledCheckRunPlan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ProfileSegmentStatus(StrEnum):
    """Where a profile segment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ProfileSegment:
    """A profile segment. Its code is unique within a tenant."""

    code: str
    name: str
    limit: int
    batch_size: int
    cost: float
    floor_value: float
    pinned: bool
    tags: list[str]
    region: str
    status: ProfileSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileSegmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ProfileSegmentStatus) -> bool:
        match self.status:
            case ProfileSegmentStatus.NEW:
                return next_ == ProfileSegmentStatus.DONE
            case ProfileSegmentStatus.QUEUED:
                return next_ == ProfileSegmentStatus.FAILED
            case ProfileSegmentStatus.RUNNING:
                return next_ == ProfileSegmentStatus.DONE
            case ProfileSegmentStatus.DONE:
                match next_:
                    case ProfileSegmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ProfileSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_exposure(self) -> float:
        return round(self.floor_value - float(self.limit), 2)

    def copy(self) -> ProfileSegment:
        return ProfileSegment(
            code=self.code,
            name=self.name,
            limit=self.limit,
            batch_size=self.batch_size,
            cost=self.cost,
            floor_value=self.floor_value,
            pinned=self.pinned,
            tags=self.tags,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_profile_segment(code: str, name: str) -> ProfileSegment:
    """Starts a profile segment in status new."""
    return ProfileSegment(
        code=code,
        name=name,
        limit=0,
        batch_size=0,
        cost=0.0,
        floor_value=0.0,
        pinned=False,
        tags=[],
        region="",
        status=ProfileSegmentStatus.NEW,
    )


class ProfileSegmentRule(Protocol):
    """A rule a profile segment must pass. Check returns its problems, or none."""

    def check(self, item: ProfileSegment) -> list[str]: ...


@dataclass
class ProfileSegmentTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ProfileSegment) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ProfileSegmentRequiredNameRule:
    message: str

    def check(self, item: ProfileSegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileSegmentLimitRangeRule:
    min: int
    max: int

    def check(self, item: ProfileSegment) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ProfileSegmentFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: ProfileSegment) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class ProfileSegmentValidator:
    """Runs every rule of a profile segment."""

    rules: list[ProfileSegmentRule]

    def validate(self, item: ProfileSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ProfileSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_segment_validator() -> ProfileSegmentValidator:
    return ProfileSegmentValidator(
        rules=[ProfileSegmentTagsLimitRule(max_count=120, banned=["weighted"]), ProfileSegmentRequiredNameRule(message="profile segment needs this field"), ProfileSegmentLimitRangeRule(min=64, max=1000), ProfileSegmentFloorValueRangeRule(min=2.6, max=1501.6)],
    )


class ProfileSegmentStore(Protocol):
    """Keeps profile segments by code."""

    def find(self, code: str) -> ProfileSegment | None: ...

    def save(self, item: ProfileSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileSegment]: ...


@dataclass
class MemoryProfileSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileSegment]
    order: list[str]

    def find(self, code: str) -> ProfileSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileSegment) -> None:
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

    def list(self) -> list[ProfileSegment]:
        out: list[ProfileSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_segment_store() -> ProfileSegmentStore:
    return MemoryProfileSegmentStore(items={}, order=[])


@dataclass
class CachedProfileSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileSegmentStore
    entries: dict[str, ProfileSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileSegment]:
        return self.inner.list()


def new_cached_profile_segment_store(
    inner: MemoryProfileSegmentStore,
    ttl: int,
    clock: Clock,
) -> ProfileSegmentStore:
    return CachedProfileSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileSegmentQuery:
    """Selects profile segments. Empty fields match all."""

    region: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileSegment) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileSegment]) -> list[ProfileSegment]:
        matched: list[ProfileSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_segments(store: ProfileSegmentStore, query: ProfileSegmentQuery) -> list[ProfileSegment]:
    return query.apply(store.list())


@dataclass
class ProfileSegmentReport:
    """Totals of profile segments by region."""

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


def build_profile_segment_report(title: str, items: list[ProfileSegment], clock: Clock) -> ProfileSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ProfileSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ProfileSegmentCoordinator:
    """Moves profile segments through their life cycle and keeps a journal of what it did."""

    store: ProfileSegmentStore
    validator: ProfileSegmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfileSegmentStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfileSegmentStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_profile_segment_coordinator(store: ProfileSegmentStore, clock: Clock) -> ProfileSegmentCoordinator:
    return ProfileSegmentCoordinator(
        store=store,
        validator=default_profile_segment_validator(),
        clock=clock,
        journal=[],
    )


def profile_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_profile_segment_code(code: str) -> str:
    """Puts a profile segment code in its canonical PS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PS-"):
        return clean
    return f"PS-{clean.replace(' ', '-')}"


def profile_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6273.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6273.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_profile_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_scheduled_check_run_plans_for_segment(items: list[ScheduledCheckRunPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_profile_segments_from_plan(items: list[ScheduledCheckRunPlan]) -> list[ProfileSegment]:
    out: list[ProfileSegment] = []
    for item in items:
        derived = new_profile_segment(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_profile_segment(item: ProfileSegment) -> str:
    return normalize_check_run_claim_code(item.code)
