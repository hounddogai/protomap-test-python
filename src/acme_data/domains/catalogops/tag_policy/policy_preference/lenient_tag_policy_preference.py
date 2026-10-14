"""Lenient tag policy preferences: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.override_item.classification_digest import ClassificationDigest
from acme_data.domains.catalogops.classification.override_item.legacy_classification_override import (
    classify_legacy_classification_override,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientTagPolicyPreferenceStatus(StrEnum):
    """Where a lenient tag policy preference is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientTagPolicyPreference:
    """One lenient tag policy preference, with what the planners need to act on it."""

    code: str
    name: str
    country: str
    capacity: int
    feature_name: str
    floor_value: float
    status: LenientTagPolicyPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientTagPolicyPreferenceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientTagPolicyPreferenceStatus) -> bool:
        match self.status:
            case LenientTagPolicyPreferenceStatus.NEW:
                match next_:
                    case LenientTagPolicyPreferenceStatus.QUEUED:
                        return True
                return False
            case LenientTagPolicyPreferenceStatus.QUEUED:
                match next_:
                    case LenientTagPolicyPreferenceStatus.FAILED:
                        return True
                return False
            case LenientTagPolicyPreferenceStatus.RUNNING:
                return next_ == LenientTagPolicyPreferenceStatus.DONE or next_ == LenientTagPolicyPreferenceStatus.FAILED
            case LenientTagPolicyPreferenceStatus.DONE:
                return next_ == LenientTagPolicyPreferenceStatus.FAILED
        return False

    def move_to(self, next_: LenientTagPolicyPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient tag policy preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient tag policy preference'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.capacity) - self.floor_value, 2)

    def copy(self) -> LenientTagPolicyPreference:
        return LenientTagPolicyPreference(
            code=self.code,
            name=self.name,
            country=self.country,
            capacity=self.capacity,
            feature_name=self.feature_name,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_lenient_tag_policy_preference(code: str, name: str) -> LenientTagPolicyPreference:
    """Starts a lenient tag policy preference in status new."""
    return LenientTagPolicyPreference(
        code=code,
        name=name,
        country="",
        capacity=0,
        feature_name="",
        floor_value=0.0,
        status=LenientTagPolicyPreferenceStatus.NEW,
    )


class LenientTagPolicyPreferenceRule(Protocol):
    """A rule a lenient tag policy preference must pass. Check returns its problems, or none."""

    def check(self, item: LenientTagPolicyPreference) -> list[str]: ...


@dataclass
class LenientTagPolicyPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: LenientTagPolicyPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientTagPolicyPreferenceRequiredNameRule:
    message: str

    def check(self, item: LenientTagPolicyPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTagPolicyPreferenceNameLengthRule:
    max_length: int

    def check(self, item: LenientTagPolicyPreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientTagPolicyPreferenceFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: LenientTagPolicyPreference) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class LenientTagPolicyPreferenceValidator:
    """Runs every rule of a lenient tag policy preference."""

    rules: list[LenientTagPolicyPreferenceRule]

    def validate(self, item: LenientTagPolicyPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientTagPolicyPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientTagPolicyPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_tag_policy_preference_validator() -> LenientTagPolicyPreferenceValidator:
    return LenientTagPolicyPreferenceValidator(
        rules=[LenientTagPolicyPreferenceCodeLengthRule(max_length=16), LenientTagPolicyPreferenceRequiredNameRule(message="lenient tag policy preference needs a value"), LenientTagPolicyPreferenceNameLengthRule(max_length=64), LenientTagPolicyPreferenceFloorValueRangeRule(min=7.9, max=2722.8)],
    )


class LenientTagPolicyPreferenceStore(Protocol):
    """Keeps lenient tag policy preferences by code."""

    def find(self, code: str) -> LenientTagPolicyPreference | None: ...

    def save(self, item: LenientTagPolicyPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientTagPolicyPreference]: ...


@dataclass
class MemoryLenientTagPolicyPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientTagPolicyPreference]
    order: list[str]

    def find(self, code: str) -> LenientTagPolicyPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientTagPolicyPreference) -> None:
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

    def list(self) -> list[LenientTagPolicyPreference]:
        out: list[LenientTagPolicyPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_tag_policy_preference_store() -> LenientTagPolicyPreferenceStore:
    return MemoryLenientTagPolicyPreferenceStore(items={}, order=[])


@dataclass
class CachedLenientTagPolicyPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientTagPolicyPreferenceStore
    entries: dict[str, LenientTagPolicyPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientTagPolicyPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientTagPolicyPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientTagPolicyPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientTagPolicyPreference]:
        return self.inner.list()


def new_cached_lenient_tag_policy_preference_store(
    inner: MemoryLenientTagPolicyPreferenceStore,
    ttl: int,
    clock: Clock,
) -> LenientTagPolicyPreferenceStore:
    return CachedLenientTagPolicyPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientTagPolicyPreferenceQuery:
    """Selects lenient tag policy preferences. Empty fields match all."""

    country: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientTagPolicyPreference) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientTagPolicyPreference]) -> list[LenientTagPolicyPreference]:
        matched: list[LenientTagPolicyPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_tag_policy_preferences(
    store: LenientTagPolicyPreferenceStore,
    query: LenientTagPolicyPreferenceQuery,
) -> list[LenientTagPolicyPreference]:
    return query.apply(store.list())


@dataclass
class LenientTagPolicyPreferenceView:
    """How screens and exports show a lenient tag policy preference."""

    code: str
    name: str
    country: str
    capacity_text: str
    feature_name_text: str
    floor_value: str
    status_label: str


def to_lenient_tag_policy_preference_view(item: LenientTagPolicyPreference) -> LenientTagPolicyPreferenceView:
    return LenientTagPolicyPreferenceView(
        code=item.code,
        name=item.name,
        country=item.country,
        capacity_text=str(item.capacity),
        feature_name_text=item.feature_name,
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_tag_policy_preference_views(
    items: list[LenientTagPolicyPreference],
) -> list[LenientTagPolicyPreferenceView]:
    views: list[LenientTagPolicyPreferenceView] = []
    for item in items:
        views.append(to_lenient_tag_policy_preference_view(item))
    return views


def sum_lenient_tag_policy_preference_view(view: LenientTagPolicyPreferenceView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_capacity) + parsed_floor_value


@dataclass
class LenientTagPolicyPreferenceService:
    """Moves lenient tag policy preferences through their life cycle and keeps a journal of what it did."""

    store: LenientTagPolicyPreferenceStore
    validator: LenientTagPolicyPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient tag policy preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientTagPolicyPreferenceStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient tag policy preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientTagPolicyPreferenceStatus.FAILED)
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


def new_lenient_tag_policy_preference_service(
    store: LenientTagPolicyPreferenceStore,
    clock: Clock,
) -> LenientTagPolicyPreferenceService:
    return LenientTagPolicyPreferenceService(
        store=store,
        validator=default_lenient_tag_policy_preference_validator(),
        clock=clock,
        journal=[],
    )


def probe_lenient_tag_policy_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-tag-policy-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_tag_policy_preference_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_lenient_tag_policy_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_tag_policy_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 82965.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 82965.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_classification_digests_for_preference(items: list[ClassificationDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_lenient_tag_policy_preferences_from_digest(
    items: list[ClassificationDigest],
) -> list[LenientTagPolicyPreference]:
    out: list[LenientTagPolicyPreference] = []
    for item in items:
        derived = new_lenient_tag_policy_preference(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def apply_lenient_tag_policy_preference(item: LenientTagPolicyPreference) -> str:
    return classify_legacy_classification_override(item.effective_value())
