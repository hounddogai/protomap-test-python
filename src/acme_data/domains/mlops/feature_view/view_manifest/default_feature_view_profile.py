"""Default feature view profiles: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.exception.pending_rollback_exception import (
    classify_pending_rollback_exception,
)
from acme_data.domains.mlops.rollback.exception.rollback_preference import RollbackPreference
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DefaultFeatureViewProfileStatus(StrEnum):
    """Where a default feature view profile is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultFeatureViewProfile:
    """A default feature view profile as the feature view team keeps it."""

    code: str
    title: str
    partition: str
    ratio: float
    drift: float
    accuracy: float
    owner_id: str
    cost: float
    status: DefaultFeatureViewProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultFeatureViewProfileStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultFeatureViewProfileStatus) -> bool:
        match self.status:
            case DefaultFeatureViewProfileStatus.OPEN:
                match next_:
                    case DefaultFeatureViewProfileStatus.IN_REVIEW:
                        return True
                return False
            case DefaultFeatureViewProfileStatus.IN_REVIEW:
                return next_ == DefaultFeatureViewProfileStatus.ARCHIVED
            case DefaultFeatureViewProfileStatus.RESOLVED:
                match next_:
                    case DefaultFeatureViewProfileStatus.ARCHIVED:
                        return True
                return False
            case DefaultFeatureViewProfileStatus.REOPENED:
                return next_ == DefaultFeatureViewProfileStatus.ARCHIVED
        return False

    def move_to(self, next_: DefaultFeatureViewProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default feature view profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default feature view profile'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.ratio - self.accuracy, 2)

    def copy(self) -> DefaultFeatureViewProfile:
        return DefaultFeatureViewProfile(
            code=self.code,
            title=self.title,
            partition=self.partition,
            ratio=self.ratio,
            drift=self.drift,
            accuracy=self.accuracy,
            owner_id=self.owner_id,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_feature_view_profile(code: str, title: str) -> DefaultFeatureViewProfile:
    """Starts a default feature view profile in status open."""
    return DefaultFeatureViewProfile(
        code=code,
        title=title,
        partition="",
        ratio=0.0,
        drift=0.0,
        accuracy=0.0,
        owner_id="",
        cost=0.0,
        status=DefaultFeatureViewProfileStatus.OPEN,
    )


class DefaultFeatureViewProfileRule(Protocol):
    """A rule a default feature view profile must pass. Check returns its problems, or none."""

    def check(self, item: DefaultFeatureViewProfile) -> list[str]: ...


@dataclass
class DefaultFeatureViewProfileCostRangeRule:
    min: float
    max: float

    def check(self, item: DefaultFeatureViewProfile) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultFeatureViewProfileCodeLengthRule:
    max_length: int

    def check(self, item: DefaultFeatureViewProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultFeatureViewProfileAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: DefaultFeatureViewProfile) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class DefaultFeatureViewProfileRequiredPartitionRule:
    message: str

    def check(self, item: DefaultFeatureViewProfile) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultFeatureViewProfileCodePrefixRule:
    prefix: str

    def check(self, item: DefaultFeatureViewProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultFeatureViewProfileRequiredOwnerIdRule:
    message: str

    def check(self, item: DefaultFeatureViewProfile) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultFeatureViewProfileValidator:
    """Runs every rule of a default feature view profile."""

    rules: list[DefaultFeatureViewProfileRule]

    def validate(self, item: DefaultFeatureViewProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultFeatureViewProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultFeatureViewProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_feature_view_profile_validator() -> DefaultFeatureViewProfileValidator:
    return DefaultFeatureViewProfileValidator(
        rules=[DefaultFeatureViewProfileCostRangeRule(min=9.6, max=4965.1), DefaultFeatureViewProfileCodeLengthRule(max_length=16), DefaultFeatureViewProfileAccuracyRangeRule(min=9.1, max=379.5), DefaultFeatureViewProfileRequiredPartitionRule(message="default feature view profile needs this field"), DefaultFeatureViewProfileCodePrefixRule(prefix="REF"), DefaultFeatureViewProfileRequiredOwnerIdRule(message="default feature view profile needs a value")],
    )


class DefaultFeatureViewProfileStore(Protocol):
    """Keeps default feature view profiles by code."""

    def find(self, code: str) -> DefaultFeatureViewProfile | None: ...

    def save(self, item: DefaultFeatureViewProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultFeatureViewProfile]: ...


@dataclass
class MemoryDefaultFeatureViewProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultFeatureViewProfile]
    order: list[str]

    def find(self, code: str) -> DefaultFeatureViewProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultFeatureViewProfile) -> None:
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

    def list(self) -> list[DefaultFeatureViewProfile]:
        out: list[DefaultFeatureViewProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_feature_view_profile_store() -> DefaultFeatureViewProfileStore:
    return MemoryDefaultFeatureViewProfileStore(items={}, order=[])


@dataclass
class CachedDefaultFeatureViewProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultFeatureViewProfileStore
    entries: dict[str, DefaultFeatureViewProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultFeatureViewProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultFeatureViewProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultFeatureViewProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultFeatureViewProfile]:
        return self.inner.list()


def new_cached_default_feature_view_profile_store(
    inner: MemoryDefaultFeatureViewProfileStore,
    ttl: int,
    clock: Clock,
) -> DefaultFeatureViewProfileStore:
    return CachedDefaultFeatureViewProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultFeatureViewProfileQuery:
    """Selects default feature view profiles. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultFeatureViewProfile) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultFeatureViewProfile]) -> list[DefaultFeatureViewProfile]:
        matched: list[DefaultFeatureViewProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_feature_view_profiles(
    store: DefaultFeatureViewProfileStore,
    query: DefaultFeatureViewProfileQuery,
) -> list[DefaultFeatureViewProfile]:
    return query.apply(store.list())


@dataclass
class DefaultFeatureViewProfileView:
    """How screens and exports show a default feature view profile."""

    code: str
    title: str
    partition_text: str
    ratio_text: str
    drift_text: str
    accuracy: str
    owner_id: str
    cost: str
    status_label: str


def to_default_feature_view_profile_view(item: DefaultFeatureViewProfile) -> DefaultFeatureViewProfileView:
    return DefaultFeatureViewProfileView(
        code=item.code,
        title=item.title,
        partition_text=item.partition,
        ratio_text=format(item.ratio, ".2f"),
        drift_text=format(item.drift, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        owner_id=item.owner_id,
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_feature_view_profile_views(
    items: list[DefaultFeatureViewProfile],
) -> list[DefaultFeatureViewProfileView]:
    views: list[DefaultFeatureViewProfileView] = []
    for item in items:
        views.append(to_default_feature_view_profile_view(item))
    return views


def sum_default_feature_view_profile_view(view: DefaultFeatureViewProfileView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_drift = float(view.drift_text)
    parsed_accuracy = float(view.accuracy)
    return parsed_ratio + parsed_drift + parsed_accuracy


def merge_default_feature_view_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_feature_view_profile_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_default_feature_view_profile_code(code: str) -> str:
    """Puts a default feature view profile code in its canonical DFVP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DFVP-"):
        return clean
    return f"DFVP-{clean.replace(' ', '-')}"


def default_feature_view_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rollback_preferences_for_profile(items: list[RollbackPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_default_feature_view_profiles_from_preference(
    items: list[RollbackPreference],
) -> list[DefaultFeatureViewProfile]:
    out: list[DefaultFeatureViewProfile] = []
    for item in items:
        derived = new_default_feature_view_profile(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def balance_default_feature_view_profile(item: DefaultFeatureViewProfile) -> str:
    return classify_pending_rollback_exception(item.adjusted_volume())
