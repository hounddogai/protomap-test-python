"""Tiered topic profiles: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.letter_schedule.dead_letter_milestone import (
    dead_letter_milestone_weight,
)
from acme_data.domains.streaming.dead_letter.letter_schedule.rolling_dead_letter_schedule import (
    RollingDeadLetterSchedule,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredTopicProfileStatus(StrEnum):
    """Where a tiered topic profile is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredTopicProfile:
    """One tiered topic profile, with what the planners need to act on it."""

    code: str
    title: str
    unit: str
    attributes: dict[str, str]
    checksum: str
    external_ref: str
    timezone: str
    channel: str
    margin: float
    status: TieredTopicProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredTopicProfileStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredTopicProfileStatus) -> bool:
        match self.status:
            case TieredTopicProfileStatus.DRAFT:
                match next_:
                    case TieredTopicProfileStatus.CLOSED:
                        return True
                return False
            case TieredTopicProfileStatus.PENDING:
                match next_:
                    case TieredTopicProfileStatus.ACTIVE:
                        return True
                return False
            case TieredTopicProfileStatus.ACTIVE:
                return next_ == TieredTopicProfileStatus.SUSPENDED or next_ == TieredTopicProfileStatus.CLOSED
            case TieredTopicProfileStatus.SUSPENDED:
                return next_ == TieredTopicProfileStatus.CLOSED
        return False

    def move_to(self, next_: TieredTopicProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered topic profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.margin

    def copy(self) -> TieredTopicProfile:
        return TieredTopicProfile(
            code=self.code,
            title=self.title,
            unit=self.unit,
            attributes=self.attributes,
            checksum=self.checksum,
            external_ref=self.external_ref,
            timezone=self.timezone,
            channel=self.channel,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_tiered_topic_profile(code: str, title: str) -> TieredTopicProfile:
    """Starts a tiered topic profile in status draft."""
    return TieredTopicProfile(
        code=code,
        title=title,
        unit="",
        attributes={},
        checksum="",
        external_ref="",
        timezone="",
        channel="",
        margin=0.0,
        status=TieredTopicProfileStatus.DRAFT,
    )


class TieredTopicProfileRule(Protocol):
    """A rule a tiered topic profile must pass. Check returns its problems, or none."""

    def check(self, item: TieredTopicProfile) -> list[str]: ...


@dataclass
class TieredTopicProfileCodeLengthRule:
    max_length: int

    def check(self, item: TieredTopicProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredTopicProfileRequiredUnitRule:
    message: str

    def check(self, item: TieredTopicProfile) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredTopicProfileAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: TieredTopicProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is missing"]
        return []


@dataclass
class TieredTopicProfileMarginRangeRule:
    min: float
    max: float

    def check(self, item: TieredTopicProfile) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class TieredTopicProfileRequiredChecksumRule:
    message: str

    def check(self, item: TieredTopicProfile) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredTopicProfileTitleLengthRule:
    max_length: int

    def check(self, item: TieredTopicProfile) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredTopicProfileValidator:
    """Runs every rule of a tiered topic profile."""

    rules: list[TieredTopicProfileRule]

    def validate(self, item: TieredTopicProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredTopicProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredTopicProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_topic_profile_validator() -> TieredTopicProfileValidator:
    return TieredTopicProfileValidator(
        rules=[TieredTopicProfileCodeLengthRule(max_length=255), TieredTopicProfileRequiredUnitRule(message="tiered topic profile needs an entry"), TieredTopicProfileAllowedChecksumRule(allowed=[]), TieredTopicProfileMarginRangeRule(min=4.9, max=3316.5), TieredTopicProfileRequiredChecksumRule(message="tiered topic profile needs an entry"), TieredTopicProfileTitleLengthRule(max_length=86400)],
    )


class TieredTopicProfileStore(Protocol):
    """Keeps tiered topic profiles by code."""

    def find(self, code: str) -> TieredTopicProfile | None: ...

    def save(self, item: TieredTopicProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredTopicProfile]: ...


@dataclass
class MemoryTieredTopicProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredTopicProfile]
    order: list[str]

    def find(self, code: str) -> TieredTopicProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredTopicProfile) -> None:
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

    def list(self) -> list[TieredTopicProfile]:
        out: list[TieredTopicProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_topic_profile_store() -> TieredTopicProfileStore:
    return MemoryTieredTopicProfileStore(items={}, order=[])


@dataclass
class CachedTieredTopicProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredTopicProfileStore
    entries: dict[str, TieredTopicProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredTopicProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredTopicProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredTopicProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredTopicProfile]:
        return self.inner.list()


def new_cached_tiered_topic_profile_store(
    inner: MemoryTieredTopicProfileStore,
    ttl: int,
    clock: Clock,
) -> TieredTopicProfileStore:
    return CachedTieredTopicProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredTopicProfileQuery:
    """Selects tiered topic profiles. Empty fields match all."""

    unit: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredTopicProfile) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredTopicProfile]) -> list[TieredTopicProfile]:
        matched: list[TieredTopicProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_topic_profiles(
    store: TieredTopicProfileStore,
    query: TieredTopicProfileQuery,
) -> list[TieredTopicProfile]:
    return query.apply(store.list())


@dataclass
class TieredTopicProfileView:
    """How screens and exports show a tiered topic profile."""

    code: str
    title: str
    unit: str
    checksum_text: str
    external_ref_text: str
    timezone_text: str
    channel: str
    margin: str
    status_label: str


def to_tiered_topic_profile_view(item: TieredTopicProfile) -> TieredTopicProfileView:
    return TieredTopicProfileView(
        code=item.code,
        title=truncate(item.title, 40),
        unit=truncate(item.unit, 40),
        checksum_text=item.checksum,
        external_ref_text=truncate(item.external_ref, 64),
        timezone_text=item.timezone,
        channel=item.channel,
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_topic_profile_views(items: list[TieredTopicProfile]) -> list[TieredTopicProfileView]:
    views: list[TieredTopicProfileView] = []
    for item in items:
        views.append(to_tiered_topic_profile_view(item))
    return views


def sum_tiered_topic_profile_view(view: TieredTopicProfileView) -> float:
    parsed_margin = float(view.margin)
    return parsed_margin


@dataclass
class TieredTopicProfileReport:
    """Totals of tiered topic profiles by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_tiered_topic_profile_report(
    title: str,
    items: list[TieredTopicProfile],
    clock: Clock,
) -> TieredTopicProfileReport:
    groups: dict[str, list[TieredTopicProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredTopicProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return TieredTopicProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredTopicProfileCoordinator:
    """Moves tiered topic profiles through their life cycle and keeps a journal of what it did."""

    store: TieredTopicProfileStore
    validator: TieredTopicProfileValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered topic profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredTopicProfileStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered topic profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredTopicProfileStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_tiered_topic_profile_coordinator(
    store: TieredTopicProfileStore,
    clock: Clock,
) -> TieredTopicProfileCoordinator:
    return TieredTopicProfileCoordinator(
        store=store,
        validator=default_tiered_topic_profile_validator(),
        clock=clock,
        journal=[],
    )


def classify_tiered_topic_profile(score: float) -> str:
    """Names the band a tiered topic profile score falls in."""
    if score < 1.3:
        return "elevated"
    if score < 10.8:
        return "medium"
    if score < 58.4:
        return "ok"
    if score < 63.8:
        return "watch"
    return "low"


def tiered_topic_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_tiered_topic_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_tiered_topic_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-topic-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_rolling_dead_letter_schedules_for_profile(items: list[RollingDeadLetterSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_tiered_topic_profiles_from_schedule(items: list[RollingDeadLetterSchedule]) -> list[TieredTopicProfile]:
    out: list[TieredTopicProfile] = []
    for item in items:
        derived = new_tiered_topic_profile(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def reconcile_tiered_topic_profile(item: TieredTopicProfile) -> float:
    return dead_letter_milestone_weight(3, True)
