"""Default tag policy preferences: the record, its validation rules, stores, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.variance.lenient_classification_slot import (
    LenientClassificationSlot,
    normalize_lenient_classification_slot_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultTagPolicyPreferenceStatus(StrEnum):
    """Where a default tag policy preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultTagPolicyPreference:
    """One default tag policy preference, with what the planners need to act on it."""

    code: str
    name: str
    channel: str
    freshness_hours: int
    owner_team: str
    grace_days: int
    status: DefaultTagPolicyPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultTagPolicyPreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultTagPolicyPreferenceStatus) -> bool:
        match self.status:
            case DefaultTagPolicyPreferenceStatus.OPEN:
                match next_:
                    case DefaultTagPolicyPreferenceStatus.IN_REVIEW | DefaultTagPolicyPreferenceStatus.RESOLVED:
                        return True
                return False
            case DefaultTagPolicyPreferenceStatus.IN_REVIEW:
                match next_:
                    case DefaultTagPolicyPreferenceStatus.REOPENED | DefaultTagPolicyPreferenceStatus.ARCHIVED:
                        return True
                return False
            case DefaultTagPolicyPreferenceStatus.RESOLVED:
                return next_ == DefaultTagPolicyPreferenceStatus.REOPENED or next_ == DefaultTagPolicyPreferenceStatus.ARCHIVED
            case DefaultTagPolicyPreferenceStatus.REOPENED:
                return next_ == DefaultTagPolicyPreferenceStatus.ARCHIVED
        return False

    def move_to(self, next_: DefaultTagPolicyPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default tag policy preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default tag policy preference'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.freshness_hours) * float(self.grace_days), 2)

    def copy(self) -> DefaultTagPolicyPreference:
        return DefaultTagPolicyPreference(
            code=self.code,
            name=self.name,
            channel=self.channel,
            freshness_hours=self.freshness_hours,
            owner_team=self.owner_team,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_default_tag_policy_preference(code: str, name: str) -> DefaultTagPolicyPreference:
    """Starts a default tag policy preference in status open."""
    return DefaultTagPolicyPreference(
        code=code,
        name=name,
        channel="",
        freshness_hours=0,
        owner_team="",
        grace_days=0,
        status=DefaultTagPolicyPreferenceStatus.OPEN,
    )


class DefaultTagPolicyPreferenceRule(Protocol):
    """A rule a default tag policy preference must pass. Check returns its problems, or none."""

    def check(self, item: DefaultTagPolicyPreference) -> list[str]: ...


@dataclass
class DefaultTagPolicyPreferenceNameLengthRule:
    max_length: int

    def check(self, item: DefaultTagPolicyPreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultTagPolicyPreferenceRequiredOwnerTeamRule:
    message: str

    def check(self, item: DefaultTagPolicyPreference) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultTagPolicyPreferenceChannelLengthRule:
    max_length: int

    def check(self, item: DefaultTagPolicyPreference) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultTagPolicyPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: DefaultTagPolicyPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultTagPolicyPreferenceRequiredNameRule:
    message: str

    def check(self, item: DefaultTagPolicyPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultTagPolicyPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: DefaultTagPolicyPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultTagPolicyPreferenceValidator:
    """Runs every rule of a default tag policy preference."""

    rules: list[DefaultTagPolicyPreferenceRule]

    def validate(self, item: DefaultTagPolicyPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultTagPolicyPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultTagPolicyPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_tag_policy_preference_validator() -> DefaultTagPolicyPreferenceValidator:
    return DefaultTagPolicyPreferenceValidator(
        rules=[DefaultTagPolicyPreferenceNameLengthRule(max_length=80), DefaultTagPolicyPreferenceRequiredOwnerTeamRule(message="default tag policy preference needs a value"), DefaultTagPolicyPreferenceChannelLengthRule(max_length=64), DefaultTagPolicyPreferenceCodePrefixRule(prefix="Q"), DefaultTagPolicyPreferenceRequiredNameRule(message="default tag policy preference needs a value"), DefaultTagPolicyPreferenceCodeLengthRule(max_length=1000)],
    )


class DefaultTagPolicyPreferenceStore(Protocol):
    """Keeps default tag policy preferences by code."""

    def find(self, code: str) -> DefaultTagPolicyPreference | None: ...

    def save(self, item: DefaultTagPolicyPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultTagPolicyPreference]: ...


@dataclass
class MemoryDefaultTagPolicyPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultTagPolicyPreference]
    order: list[str]

    def find(self, code: str) -> DefaultTagPolicyPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultTagPolicyPreference) -> None:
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

    def list(self) -> list[DefaultTagPolicyPreference]:
        out: list[DefaultTagPolicyPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_tag_policy_preference_store() -> DefaultTagPolicyPreferenceStore:
    return MemoryDefaultTagPolicyPreferenceStore(items={}, order=[])


@dataclass
class CachedDefaultTagPolicyPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultTagPolicyPreferenceStore
    entries: dict[str, DefaultTagPolicyPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultTagPolicyPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultTagPolicyPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultTagPolicyPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultTagPolicyPreference]:
        return self.inner.list()


def new_cached_default_tag_policy_preference_store(
    inner: MemoryDefaultTagPolicyPreferenceStore,
    ttl: int,
    clock: Clock,
) -> DefaultTagPolicyPreferenceStore:
    return CachedDefaultTagPolicyPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultTagPolicyPreferenceQuery:
    """Selects default tag policy preferences. Empty fields match all."""

    channel: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultTagPolicyPreference) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultTagPolicyPreference]) -> list[DefaultTagPolicyPreference]:
        matched: list[DefaultTagPolicyPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_tag_policy_preferences(
    store: DefaultTagPolicyPreferenceStore,
    query: DefaultTagPolicyPreferenceQuery,
) -> list[DefaultTagPolicyPreference]:
    return query.apply(store.list())


@dataclass
class DefaultTagPolicyPreferenceManager:
    """Moves default tag policy preferences through their life cycle and keeps a journal of what it did."""

    store: DefaultTagPolicyPreferenceStore
    validator: DefaultTagPolicyPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default tag policy preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultTagPolicyPreferenceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default tag policy preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultTagPolicyPreferenceStatus.ARCHIVED)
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


def new_default_tag_policy_preference_manager(
    store: DefaultTagPolicyPreferenceStore,
    clock: Clock,
) -> DefaultTagPolicyPreferenceManager:
    return DefaultTagPolicyPreferenceManager(
        store=store,
        validator=default_default_tag_policy_preference_validator(),
        clock=clock,
        journal=[],
    )


def merge_default_tag_policy_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_tag_policy_preference_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_default_tag_policy_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-tag-policy-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def default_tag_policy_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def summarize_lenient_classification_slots_for_preference(
    items: list[LenientClassificationSlot],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_default_tag_policy_preferences_from_slot(
    items: list[LenientClassificationSlot],
) -> list[DefaultTagPolicyPreference]:
    out: list[DefaultTagPolicyPreference] = []
    for item in items:
        derived = new_default_tag_policy_preference(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_default_tag_policy_preference(item: DefaultTagPolicyPreference) -> str:
    return normalize_lenient_classification_slot_code(item.code)
