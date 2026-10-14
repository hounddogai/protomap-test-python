"""Tag policy profiles: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TagPolicyProfileStatus(StrEnum):
    """Where a tag policy profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TagPolicyProfile:
    """A tag policy profile. Its code is unique within a tenant."""

    code: str
    label: str
    amount: float
    title: str
    attempts: int
    owner_team: str
    duration_minutes: int
    freshness_hours: int
    cost: float
    status: TagPolicyProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TagPolicyProfileStatus) -> bool:
        match self.status:
            case TagPolicyProfileStatus.PROPOSED:
                return next_ == TagPolicyProfileStatus.REJECTED
            case TagPolicyProfileStatus.APPROVED:
                return next_ == TagPolicyProfileStatus.REJECTED
            case TagPolicyProfileStatus.REJECTED:
                return next_ == TagPolicyProfileStatus.WITHDRAWN
        return False

    def move_to(self, next_: TagPolicyProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_total(self) -> float:
        return round(float(self.duration_minutes) - float(self.freshness_hours), 2)

    def copy(self) -> TagPolicyProfile:
        return TagPolicyProfile(
            code=self.code,
            label=self.label,
            amount=self.amount,
            title=self.title,
            attempts=self.attempts,
            owner_team=self.owner_team,
            duration_minutes=self.duration_minutes,
            freshness_hours=self.freshness_hours,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tag_policy_profile(code: str, label: str) -> TagPolicyProfile:
    """Starts a tag policy profile in status proposed."""
    return TagPolicyProfile(
        code=code,
        label=label,
        amount=0.0,
        title="",
        attempts=0,
        owner_team="",
        duration_minutes=0,
        freshness_hours=0,
        cost=0.0,
        status=TagPolicyProfileStatus.PROPOSED,
    )


class TagPolicyProfileRule(Protocol):
    """A rule a tag policy profile must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyProfile) -> list[str]: ...


@dataclass
class TagPolicyProfileTitleLengthRule:
    max_length: int

    def check(self, item: TagPolicyProfile) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyProfileCodeLengthRule:
    max_length: int

    def check(self, item: TagPolicyProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyProfileRequiredCodeRule:
    message: str

    def check(self, item: TagPolicyProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyProfileCodePrefixRule:
    prefix: str

    def check(self, item: TagPolicyProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TagPolicyProfileValidator:
    """Runs every rule of a tag policy profile."""

    rules: list[TagPolicyProfileRule]

    def validate(self, item: TagPolicyProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_profile_validator() -> TagPolicyProfileValidator:
    return TagPolicyProfileValidator(
        rules=[TagPolicyProfileTitleLengthRule(max_length=255), TagPolicyProfileCodeLengthRule(max_length=1000), TagPolicyProfileRequiredCodeRule(message="tag policy profile needs this field"), TagPolicyProfileCodePrefixRule(prefix="ACM")],
    )


class TagPolicyProfileStore(Protocol):
    """Keeps tag policy profiles by code."""

    def find(self, code: str) -> TagPolicyProfile | None: ...

    def save(self, item: TagPolicyProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyProfile]: ...


@dataclass
class MemoryTagPolicyProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyProfile]
    order: list[str]

    def find(self, code: str) -> TagPolicyProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyProfile) -> None:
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

    def list(self) -> list[TagPolicyProfile]:
        out: list[TagPolicyProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_profile_store() -> TagPolicyProfileStore:
    return MemoryTagPolicyProfileStore(items={}, order=[])


@dataclass
class CachedTagPolicyProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyProfileStore
    entries: dict[str, TagPolicyProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyProfile]:
        return self.inner.list()


def new_cached_tag_policy_profile_store(
    inner: MemoryTagPolicyProfileStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyProfileStore:
    return CachedTagPolicyProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyProfileQuery:
    """Selects tag policy profiles. Empty fields match all."""

    owner_team: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyProfile) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyProfile]) -> list[TagPolicyProfile]:
        matched: list[TagPolicyProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_profiles(store: TagPolicyProfileStore, query: TagPolicyProfileQuery) -> list[TagPolicyProfile]:
    return query.apply(store.list())


@dataclass
class TagPolicyProfileView:
    """How screens and exports show a tag policy profile."""

    code: str
    label: str
    amount: str
    title: str
    attempts: str
    owner_team_text: str
    duration_minutes_text: str
    freshness_hours: str
    cost: str
    status_label: str


def to_tag_policy_profile_view(item: TagPolicyProfile) -> TagPolicyProfileView:
    return TagPolicyProfileView(
        code=item.code,
        label=item.label,
        amount=format(item.amount, ".2f"),
        title=item.title,
        attempts=str(item.attempts),
        owner_team_text=truncate(item.owner_team, 120),
        duration_minutes_text=str(item.duration_minutes),
        freshness_hours=str(item.freshness_hours),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_profile_views(items: list[TagPolicyProfile]) -> list[TagPolicyProfileView]:
    views: list[TagPolicyProfileView] = []
    for item in items:
        views.append(to_tag_policy_profile_view(item))
    return views


def sum_tag_policy_profile_view(view: TagPolicyProfileView) -> float:
    parsed_amount = float(view.amount)
    parsed_attempts = int(view.attempts)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return parsed_amount + float(parsed_attempts) + float(parsed_duration_minutes)


def tag_policy_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_tag_policy_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tag-policy-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def tag_policy_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 58233.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 58233.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tag_policy_profile_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
