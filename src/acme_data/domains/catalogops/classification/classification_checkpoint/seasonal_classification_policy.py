"""Seasonal classification policies: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class SeasonalClassificationPolicyStatus(StrEnum):
    """Where a seasonal classification policy is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalClassificationPolicy:
    """One seasonal classification policy, with what the planners need to act on it."""

    code: str
    label: str
    row_count: int
    schema_version: int
    owner_team: str
    currency: str
    starts_at: int
    watermark: int
    phone: str
    ratio: float
    status: SeasonalClassificationPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalClassificationPolicyStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalClassificationPolicyStatus) -> bool:
        match self.status:
            case SeasonalClassificationPolicyStatus.PROPOSED:
                return next_ == SeasonalClassificationPolicyStatus.APPROVED or next_ == SeasonalClassificationPolicyStatus.REJECTED
            case SeasonalClassificationPolicyStatus.APPROVED:
                match next_:
                    case SeasonalClassificationPolicyStatus.REJECTED | SeasonalClassificationPolicyStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalClassificationPolicyStatus.REJECTED:
                return next_ == SeasonalClassificationPolicyStatus.WITHDRAWN
        return False

    def move_to(self, next_: SeasonalClassificationPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal classification policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'seasonal classification policy'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.ratio * float(self.row_count), 2)

    def copy(self) -> SeasonalClassificationPolicy:
        return SeasonalClassificationPolicy(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            schema_version=self.schema_version,
            owner_team=self.owner_team,
            currency=self.currency,
            starts_at=self.starts_at,
            watermark=self.watermark,
            phone=self.phone,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_seasonal_classification_policy(code: str, label: str) -> SeasonalClassificationPolicy:
    """Starts a seasonal classification policy in status proposed."""
    return SeasonalClassificationPolicy(
        code=code,
        label=label,
        row_count=0,
        schema_version=0,
        owner_team="",
        currency="",
        starts_at=0,
        watermark=0,
        phone="",
        ratio=0.0,
        status=SeasonalClassificationPolicyStatus.PROPOSED,
    )


class SeasonalClassificationPolicyRule(Protocol):
    """A rule a seasonal classification policy must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalClassificationPolicy) -> list[str]: ...


@dataclass
class SeasonalClassificationPolicyRequiredOwnerTeamRule:
    message: str

    def check(self, item: SeasonalClassificationPolicy) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalClassificationPolicyRequiredCodeRule:
    message: str

    def check(self, item: SeasonalClassificationPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalClassificationPolicyAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: SeasonalClassificationPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is stale"]
        return []


@dataclass
class SeasonalClassificationPolicySchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalClassificationPolicy) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalClassificationPolicyCurrencyLengthRule:
    max_length: int

    def check(self, item: SeasonalClassificationPolicy) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalClassificationPolicyValidator:
    """Runs every rule of a seasonal classification policy."""

    rules: list[SeasonalClassificationPolicyRule]

    def validate(self, item: SeasonalClassificationPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalClassificationPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalClassificationPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_classification_policy_validator() -> SeasonalClassificationPolicyValidator:
    return SeasonalClassificationPolicyValidator(
        rules=[SeasonalClassificationPolicyRequiredOwnerTeamRule(message="seasonal classification policy needs this field"), SeasonalClassificationPolicyRequiredCodeRule(message="seasonal classification policy needs an entry"), SeasonalClassificationPolicyAllowedOwnerTeamRule(allowed=["primary", "capped", "adaptive"]), SeasonalClassificationPolicySchemaVersionRangeRule(min=80, max=3600), SeasonalClassificationPolicyCurrencyLengthRule(max_length=120)],
    )


class SeasonalClassificationPolicyStore(Protocol):
    """Keeps seasonal classification policies by code."""

    def find(self, code: str) -> SeasonalClassificationPolicy | None: ...

    def save(self, item: SeasonalClassificationPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalClassificationPolicy]: ...


@dataclass
class MemorySeasonalClassificationPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalClassificationPolicy]
    order: list[str]

    def find(self, code: str) -> SeasonalClassificationPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalClassificationPolicy) -> None:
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

    def list(self) -> list[SeasonalClassificationPolicy]:
        out: list[SeasonalClassificationPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_classification_policy_store() -> SeasonalClassificationPolicyStore:
    return MemorySeasonalClassificationPolicyStore(items={}, order=[])


@dataclass
class CachedSeasonalClassificationPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalClassificationPolicyStore
    entries: dict[str, SeasonalClassificationPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalClassificationPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalClassificationPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalClassificationPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalClassificationPolicy]:
        return self.inner.list()


def new_cached_seasonal_classification_policy_store(
    inner: MemorySeasonalClassificationPolicyStore,
    ttl: int,
    clock: Clock,
) -> SeasonalClassificationPolicyStore:
    return CachedSeasonalClassificationPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalClassificationPolicyQuery:
    """Selects seasonal classification policies. Empty fields match all."""

    owner_team: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalClassificationPolicy) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalClassificationPolicy]) -> list[SeasonalClassificationPolicy]:
        matched: list[SeasonalClassificationPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_classification_policies(
    store: SeasonalClassificationPolicyStore,
    query: SeasonalClassificationPolicyQuery,
) -> list[SeasonalClassificationPolicy]:
    return query.apply(store.list())


@dataclass
class SeasonalClassificationPolicyCoordinator:
    """Moves seasonal classification policies through their life cycle and keeps a journal of what it did."""

    store: SeasonalClassificationPolicyStore
    validator: SeasonalClassificationPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal classification policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalClassificationPolicyStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal classification policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalClassificationPolicyStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_classification_policy_coordinator(
    store: SeasonalClassificationPolicyStore,
    clock: Clock,
) -> SeasonalClassificationPolicyCoordinator:
    return SeasonalClassificationPolicyCoordinator(
        store=store,
        validator=default_seasonal_classification_policy_validator(),
        clock=clock,
        journal=[],
    )


def seasonal_classification_policy_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def seasonal_classification_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
