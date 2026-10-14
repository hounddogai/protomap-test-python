"""Weighted purpose profiles: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedPurposeProfileStatus(StrEnum):
    """Where a weighted purpose profile is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedPurposeProfile:
    """The record of a weighted purpose profile and its current status."""

    code: str
    name: str
    active: bool
    segment: str
    description: str
    row_count: int
    tags: list[str]
    sample_rate: float
    phone: str
    reviewer: str
    region: str
    status: WeightedPurposeProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedPurposeProfileStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedPurposeProfileStatus) -> bool:
        match self.status:
            case WeightedPurposeProfileStatus.IDLE:
                return next_ == WeightedPurposeProfileStatus.WARMING
            case WeightedPurposeProfileStatus.WARMING:
                return next_ == WeightedPurposeProfileStatus.READY or next_ == WeightedPurposeProfileStatus.STOPPED
            case WeightedPurposeProfileStatus.READY:
                match next_:
                    case WeightedPurposeProfileStatus.STOPPED:
                        return True
                return False
            case WeightedPurposeProfileStatus.DRAINING:
                match next_:
                    case WeightedPurposeProfileStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedPurposeProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted purpose profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_exposure(self) -> float:
        return round(self.sample_rate - float(self.row_count), 2)

    def copy(self) -> WeightedPurposeProfile:
        return WeightedPurposeProfile(
            code=self.code,
            name=self.name,
            active=self.active,
            segment=self.segment,
            description=self.description,
            row_count=self.row_count,
            tags=self.tags,
            sample_rate=self.sample_rate,
            phone=self.phone,
            reviewer=self.reviewer,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_weighted_purpose_profile(code: str, name: str) -> WeightedPurposeProfile:
    """Starts a weighted purpose profile in status idle."""
    return WeightedPurposeProfile(
        code=code,
        name=name,
        active=False,
        segment="",
        description="",
        row_count=0,
        tags=[],
        sample_rate=0.0,
        phone="",
        reviewer="",
        region="",
        status=WeightedPurposeProfileStatus.IDLE,
    )


class WeightedPurposeProfileRule(Protocol):
    """A rule a weighted purpose profile must pass. Check returns its problems, or none."""

    def check(self, item: WeightedPurposeProfile) -> list[str]: ...


@dataclass
class WeightedPurposeProfileRequiredSegmentRule:
    message: str

    def check(self, item: WeightedPurposeProfile) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedPurposeProfileRowCountRangeRule:
    min: int
    max: int

    def check(self, item: WeightedPurposeProfile) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedPurposeProfileTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: WeightedPurposeProfile) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class WeightedPurposeProfileCodeLengthRule:
    max_length: int

    def check(self, item: WeightedPurposeProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedPurposeProfileRequiredCodeRule:
    message: str

    def check(self, item: WeightedPurposeProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedPurposeProfileValidator:
    """Runs every rule of a weighted purpose profile."""

    rules: list[WeightedPurposeProfileRule]

    def validate(self, item: WeightedPurposeProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedPurposeProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedPurposeProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_purpose_profile_validator() -> WeightedPurposeProfileValidator:
    return WeightedPurposeProfileValidator(
        rules=[WeightedPurposeProfileRequiredSegmentRule(message="weighted purpose profile needs a value"), WeightedPurposeProfileRowCountRangeRule(min=255, max=1000), WeightedPurposeProfileTagsLimitRule(max_count=80, banned=["legacy"]), WeightedPurposeProfileCodeLengthRule(max_length=80), WeightedPurposeProfileRequiredCodeRule(message="weighted purpose profile needs an entry")],
    )


class WeightedPurposeProfileStore(Protocol):
    """Keeps weighted purpose profiles by code."""

    def find(self, code: str) -> WeightedPurposeProfile | None: ...

    def save(self, item: WeightedPurposeProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedPurposeProfile]: ...


@dataclass
class MemoryWeightedPurposeProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedPurposeProfile]
    order: list[str]

    def find(self, code: str) -> WeightedPurposeProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedPurposeProfile) -> None:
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

    def list(self) -> list[WeightedPurposeProfile]:
        out: list[WeightedPurposeProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_purpose_profile_store() -> WeightedPurposeProfileStore:
    return MemoryWeightedPurposeProfileStore(items={}, order=[])


@dataclass
class CachedWeightedPurposeProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedPurposeProfileStore
    entries: dict[str, WeightedPurposeProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedPurposeProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedPurposeProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedPurposeProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedPurposeProfile]:
        return self.inner.list()


def new_cached_weighted_purpose_profile_store(
    inner: MemoryWeightedPurposeProfileStore,
    ttl: int,
    clock: Clock,
) -> WeightedPurposeProfileStore:
    return CachedWeightedPurposeProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedPurposeProfileQuery:
    """Selects weighted purpose profiles. Empty fields match all."""

    segment: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedPurposeProfile) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedPurposeProfile]) -> list[WeightedPurposeProfile]:
        matched: list[WeightedPurposeProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_purpose_profiles(
    store: WeightedPurposeProfileStore,
    query: WeightedPurposeProfileQuery,
) -> list[WeightedPurposeProfile]:
    return query.apply(store.list())


@dataclass
class WeightedPurposeProfileView:
    """How screens and exports show a weighted purpose profile."""

    code: str
    name: str
    active_text: str
    segment: str
    description: str
    row_count: str
    sample_rate: str
    phone_text: str
    reviewer: str
    region_text: str
    status_label: str


def to_weighted_purpose_profile_view(item: WeightedPurposeProfile) -> WeightedPurposeProfileView:
    return WeightedPurposeProfileView(
        code=truncate(item.code, 64),
        name=item.name,
        active_text=f"{item.active}",
        segment=item.segment,
        description=truncate(item.description, 80),
        row_count=str(item.row_count),
        sample_rate=format(item.sample_rate, ".2f"),
        phone_text=truncate(item.phone, 80),
        reviewer=item.reviewer,
        region_text=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_purpose_profile_views(items: list[WeightedPurposeProfile]) -> list[WeightedPurposeProfileView]:
    views: list[WeightedPurposeProfileView] = []
    for item in items:
        views.append(to_weighted_purpose_profile_view(item))
    return views


def sum_weighted_purpose_profile_view(view: WeightedPurposeProfileView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_row_count) + parsed_sample_rate


@dataclass
class WeightedPurposeProfileReport:
    """Totals of weighted purpose profiles by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_weighted_purpose_profile_report(
    title: str,
    items: list[WeightedPurposeProfile],
    clock: Clock,
) -> WeightedPurposeProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WeightedPurposeProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedPurposeProfileCoordinator:
    """Moves weighted purpose profiles through their life cycle and keeps a journal of what it did."""

    store: WeightedPurposeProfileStore
    validator: WeightedPurposeProfileValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted purpose profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedPurposeProfileStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted purpose profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedPurposeProfileStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_weighted_purpose_profile_coordinator(
    store: WeightedPurposeProfileStore,
    clock: Clock,
) -> WeightedPurposeProfileCoordinator:
    return WeightedPurposeProfileCoordinator(
        store=store,
        validator=default_weighted_purpose_profile_validator(),
        clock=clock,
        journal=[],
    )


def normalize_weighted_purpose_profile_code(code: str) -> str:
    """Puts a weighted purpose profile code in its canonical WPP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WPP-"):
        return clean
    return f"WPP-{clean.replace(' ', '-')}"


def weighted_purpose_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
