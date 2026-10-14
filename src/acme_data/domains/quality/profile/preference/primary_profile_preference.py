"""Primary profile preferences: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimaryProfilePreferenceStatus(StrEnum):
    """Where a primary profile preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryProfilePreference:
    """One primary profile preference, with what the planners need to act on it."""

    code: str
    title: str
    source: str
    sample_rate: float
    column: str
    version: int
    grace_days: int
    notes: str
    channel: str
    status: PrimaryProfilePreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryProfilePreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryProfilePreferenceStatus) -> bool:
        match self.status:
            case PrimaryProfilePreferenceStatus.OPEN:
                return next_ == PrimaryProfilePreferenceStatus.RESOLVED
            case PrimaryProfilePreferenceStatus.IN_REVIEW:
                return next_ == PrimaryProfilePreferenceStatus.RESOLVED or next_ == PrimaryProfilePreferenceStatus.ARCHIVED
            case PrimaryProfilePreferenceStatus.RESOLVED:
                match next_:
                    case PrimaryProfilePreferenceStatus.ARCHIVED:
                        return True
                return False
            case PrimaryProfilePreferenceStatus.REOPENED:
                match next_:
                    case PrimaryProfilePreferenceStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryProfilePreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary profile preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_load(self) -> float:
        return round(self.sample_rate + float(self.version), 2)

    def copy(self) -> PrimaryProfilePreference:
        return PrimaryProfilePreference(
            code=self.code,
            title=self.title,
            source=self.source,
            sample_rate=self.sample_rate,
            column=self.column,
            version=self.version,
            grace_days=self.grace_days,
            notes=self.notes,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_profile_preference(code: str, title: str) -> PrimaryProfilePreference:
    """Starts a primary profile preference in status open."""
    return PrimaryProfilePreference(
        code=code,
        title=title,
        source="",
        sample_rate=0.0,
        column="",
        version=0,
        grace_days=0,
        notes="",
        channel="",
        status=PrimaryProfilePreferenceStatus.OPEN,
    )


class PrimaryProfilePreferenceRule(Protocol):
    """A rule a primary profile preference must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryProfilePreference) -> list[str]: ...


@dataclass
class PrimaryProfilePreferenceRequiredCodeRule:
    message: str

    def check(self, item: PrimaryProfilePreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryProfilePreferenceTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryProfilePreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryProfilePreferenceGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryProfilePreference) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class PrimaryProfilePreferenceCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryProfilePreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryProfilePreferenceColumnLengthRule:
    max_length: int

    def check(self, item: PrimaryProfilePreference) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryProfilePreferenceSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryProfilePreference) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryProfilePreferenceValidator:
    """Runs every rule of a primary profile preference."""

    rules: list[PrimaryProfilePreferenceRule]

    def validate(self, item: PrimaryProfilePreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryProfilePreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryProfilePreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_profile_preference_validator() -> PrimaryProfilePreferenceValidator:
    return PrimaryProfilePreferenceValidator(
        rules=[PrimaryProfilePreferenceRequiredCodeRule(message="primary profile preference needs this field"), PrimaryProfilePreferenceTitleLengthRule(max_length=3600), PrimaryProfilePreferenceGraceDaysRangeRule(min=64, max=3600), PrimaryProfilePreferenceCodePrefixRule(prefix="X"), PrimaryProfilePreferenceColumnLengthRule(max_length=80), PrimaryProfilePreferenceSampleRateRangeRule(min=6.2, max=1611.4)],
    )


class PrimaryProfilePreferenceStore(Protocol):
    """Keeps primary profile preferences by code."""

    def find(self, code: str) -> PrimaryProfilePreference | None: ...

    def save(self, item: PrimaryProfilePreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryProfilePreference]: ...


@dataclass
class MemoryPrimaryProfilePreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryProfilePreference]
    order: list[str]

    def find(self, code: str) -> PrimaryProfilePreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryProfilePreference) -> None:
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

    def list(self) -> list[PrimaryProfilePreference]:
        out: list[PrimaryProfilePreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_profile_preference_store() -> PrimaryProfilePreferenceStore:
    return MemoryPrimaryProfilePreferenceStore(items={}, order=[])


@dataclass
class CachedPrimaryProfilePreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryProfilePreferenceStore
    entries: dict[str, PrimaryProfilePreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryProfilePreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryProfilePreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryProfilePreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryProfilePreference]:
        return self.inner.list()


def new_cached_primary_profile_preference_store(
    inner: MemoryPrimaryProfilePreferenceStore,
    ttl: int,
    clock: Clock,
) -> PrimaryProfilePreferenceStore:
    return CachedPrimaryProfilePreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryProfilePreferenceQuery:
    """Selects primary profile preferences. Empty fields match all."""

    source: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryProfilePreference) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryProfilePreference]) -> list[PrimaryProfilePreference]:
        matched: list[PrimaryProfilePreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_profile_preferences(
    store: PrimaryProfilePreferenceStore,
    query: PrimaryProfilePreferenceQuery,
) -> list[PrimaryProfilePreference]:
    return query.apply(store.list())


@dataclass
class PrimaryProfilePreferenceView:
    """How screens and exports show a primary profile preference."""

    code: str
    title: str
    source: str
    sample_rate: str
    column: str
    version: str
    grace_days: str
    notes: str
    channel: str
    status_label: str


def to_primary_profile_preference_view(item: PrimaryProfilePreference) -> PrimaryProfilePreferenceView:
    return PrimaryProfilePreferenceView(
        code=truncate(item.code, 64),
        title=item.title,
        source=item.source,
        sample_rate=format(item.sample_rate, ".2f"),
        column=item.column,
        version=str(item.version),
        grace_days=str(item.grace_days),
        notes=item.notes,
        channel=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_primary_profile_preference_views(
    items: list[PrimaryProfilePreference],
) -> list[PrimaryProfilePreferenceView]:
    views: list[PrimaryProfilePreferenceView] = []
    for item in items:
        views.append(to_primary_profile_preference_view(item))
    return views


def sum_primary_profile_preference_view(view: PrimaryProfilePreferenceView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_version = int(view.version)
    parsed_grace_days = int(view.grace_days)
    return parsed_sample_rate + float(parsed_version) + float(parsed_grace_days)


@dataclass
class PrimaryProfilePreferenceDesk:
    """Moves primary profile preferences through their life cycle and keeps a journal of what it did."""

    store: PrimaryProfilePreferenceStore
    validator: PrimaryProfilePreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary profile preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryProfilePreferenceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary profile preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryProfilePreferenceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_primary_profile_preference_desk(
    store: PrimaryProfilePreferenceStore,
    clock: Clock,
) -> PrimaryProfilePreferenceDesk:
    return PrimaryProfilePreferenceDesk(
        store=store,
        validator=default_primary_profile_preference_validator(),
        clock=clock,
        journal=[],
    )


def probe_primary_profile_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-profile-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_profile_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63499.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63499.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_primary_profile_preference(score: float) -> str:
    """Names the band a primary profile preference score falls in."""
    if score < 7.9:
        return "high"
    if score < 9.3:
        return "critical"
    if score < 72.2:
        return "watch"
    if score < 85.1:
        return "minimal"
    return "medium"
