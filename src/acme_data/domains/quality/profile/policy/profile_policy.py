"""Profile policies: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.manifests.manual_incident_threshold import ManualIncidentThreshold
from acme_data.domains.quality.incident.manifests.strict_incident_bundle import (
    normalize_strict_incident_bundle_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ProfilePolicyStatus(StrEnum):
    """Where a profile policy is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ProfilePolicy:
    """A profile policy. Its code is unique within a tenant."""

    code: str
    title: str
    owner_team: str
    ends_at: int
    contact_email: str
    source: str
    attributes: dict[str, str]
    amount: float
    status: ProfilePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfilePolicyStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ProfilePolicyStatus) -> bool:
        match self.status:
            case ProfilePolicyStatus.PROPOSED:
                return next_ == ProfilePolicyStatus.APPROVED
            case ProfilePolicyStatus.APPROVED:
                return next_ == ProfilePolicyStatus.REJECTED
            case ProfilePolicyStatus.REJECTED:
                match next_:
                    case ProfilePolicyStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ProfilePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(self.amount + float(self.ends_at), 2)

    def copy(self) -> ProfilePolicy:
        return ProfilePolicy(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            ends_at=self.ends_at,
            contact_email=self.contact_email,
            source=self.source,
            attributes=self.attributes,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_profile_policy(code: str, title: str) -> ProfilePolicy:
    """Starts a profile policy in status proposed."""
    return ProfilePolicy(
        code=code,
        title=title,
        owner_team="",
        ends_at=0,
        contact_email="",
        source="",
        attributes={},
        amount=0.0,
        status=ProfilePolicyStatus.PROPOSED,
    )


class ProfilePolicyRule(Protocol):
    """A rule a profile policy must pass. Check returns its problems, or none."""

    def check(self, item: ProfilePolicy) -> list[str]: ...


@dataclass
class ProfilePolicyCodeLengthRule:
    max_length: int

    def check(self, item: ProfilePolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfilePolicyRequiredTitleRule:
    message: str

    def check(self, item: ProfilePolicy) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfilePolicyOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ProfilePolicy) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfilePolicyValidator:
    """Runs every rule of a profile policy."""

    rules: list[ProfilePolicyRule]

    def validate(self, item: ProfilePolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ProfilePolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfilePolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_policy_validator() -> ProfilePolicyValidator:
    return ProfilePolicyValidator(
        rules=[ProfilePolicyCodeLengthRule(max_length=80), ProfilePolicyRequiredTitleRule(message="profile policy needs a value"), ProfilePolicyOwnerTeamLengthRule(max_length=64)],
    )


class ProfilePolicyStore(Protocol):
    """Keeps profile policies by code."""

    def find(self, code: str) -> ProfilePolicy | None: ...

    def save(self, item: ProfilePolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfilePolicy]: ...


@dataclass
class MemoryProfilePolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfilePolicy]
    order: list[str]

    def find(self, code: str) -> ProfilePolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfilePolicy) -> None:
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

    def list(self) -> list[ProfilePolicy]:
        out: list[ProfilePolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_policy_store() -> ProfilePolicyStore:
    return MemoryProfilePolicyStore(items={}, order=[])


@dataclass
class CachedProfilePolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfilePolicyStore
    entries: dict[str, ProfilePolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfilePolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfilePolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfilePolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfilePolicy]:
        return self.inner.list()


def new_cached_profile_policy_store(inner: MemoryProfilePolicyStore, ttl: int, clock: Clock) -> ProfilePolicyStore:
    return CachedProfilePolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfilePolicyQuery:
    """Selects profile policies. Empty fields match all."""

    owner_team: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ProfilePolicy) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfilePolicy]) -> list[ProfilePolicy]:
        matched: list[ProfilePolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_policies(store: ProfilePolicyStore, query: ProfilePolicyQuery) -> list[ProfilePolicy]:
    return query.apply(store.list())


@dataclass
class ProfilePolicyView:
    """How screens and exports show a profile policy."""

    code: str
    title_text: str
    owner_team_text: str
    ends_at_text: str
    contact_email: str
    source: str
    amount: str
    status_label: str


def to_profile_policy_view(item: ProfilePolicy) -> ProfilePolicyView:
    return ProfilePolicyView(
        code=truncate(item.code, 80),
        title_text=truncate(item.title, 120),
        owner_team_text=item.owner_team,
        ends_at_text=str(item.ends_at),
        contact_email=item.contact_email,
        source=item.source,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_profile_policy_views(items: list[ProfilePolicy]) -> list[ProfilePolicyView]:
    views: list[ProfilePolicyView] = []
    for item in items:
        views.append(to_profile_policy_view(item))
    return views


def sum_profile_policy_view(view: ProfilePolicyView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_amount = float(view.amount)
    return float(parsed_ends_at) + parsed_amount


@dataclass
class ProfilePolicyCoordinator:
    """Moves profile policies through their life cycle and keeps a journal of what it did."""

    store: ProfilePolicyStore
    validator: ProfilePolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfilePolicyStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfilePolicyStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_profile_policy_coordinator(store: ProfilePolicyStore, clock: Clock) -> ProfilePolicyCoordinator:
    return ProfilePolicyCoordinator(
        store=store,
        validator=default_profile_policy_validator(),
        clock=clock,
        journal=[],
    )


def probe_profile_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def profile_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51727.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51727.0:
            break
        spent += amount
        accepted += 1
    return accepted


def profile_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def summarize_manual_incident_thresholds_for_policy(items: list[ManualIncidentThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_profile_policies_from_threshold(items: list[ManualIncidentThreshold]) -> list[ProfilePolicy]:
    out: list[ProfilePolicy] = []
    for item in items:
        derived = new_profile_policy(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_profile_policy(item: ProfilePolicy) -> str:
    return normalize_strict_incident_bundle_code(item.code)
