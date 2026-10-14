"""Legacy join path claims: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.entry_tier.adaptive_cache_entry_proposal import (
    normalize_adaptive_cache_entry_proposal_code,
)
from acme_data.domains.semantic.cache_entry.entry_tier.primary_cache_entry_tier import PrimaryCacheEntryTier
from acme_data.domains.semantic.view.milestone.lenient_view_milestone import classify_lenient_view_milestone
from acme_data.domains.semantic.view.milestone.manual_view_threshold import ManualViewThreshold
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyJoinPathClaimStatus(StrEnum):
    """Where a legacy join path claim is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyJoinPathClaim:
    """A legacy join path claim. Its code is unique within a tenant."""

    code: str
    name: str
    dataset_id: str
    active: bool
    attributes: dict[str, str]
    description: str
    expires_at: int
    partition: str
    status: LegacyJoinPathClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyJoinPathClaimStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyJoinPathClaimStatus) -> bool:
        match self.status:
            case LegacyJoinPathClaimStatus.REQUESTED:
                match next_:
                    case LegacyJoinPathClaimStatus.EXPIRED:
                        return True
                return False
            case LegacyJoinPathClaimStatus.GRANTED:
                return next_ == LegacyJoinPathClaimStatus.REVOKED or next_ == LegacyJoinPathClaimStatus.EXPIRED
            case LegacyJoinPathClaimStatus.REVOKED:
                return next_ == LegacyJoinPathClaimStatus.EXPIRED
        return False

    def move_to(self, next_: LegacyJoinPathClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy join path claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> LegacyJoinPathClaim:
        return LegacyJoinPathClaim(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            active=self.active,
            attributes=self.attributes,
            description=self.description,
            expires_at=self.expires_at,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_join_path_claim(code: str, name: str) -> LegacyJoinPathClaim:
    """Starts a legacy join path claim in status requested."""
    return LegacyJoinPathClaim(
        code=code,
        name=name,
        dataset_id="",
        active=False,
        attributes={},
        description="",
        expires_at=0,
        partition="",
        status=LegacyJoinPathClaimStatus.REQUESTED,
    )


class LegacyJoinPathClaimRule(Protocol):
    """A rule a legacy join path claim must pass. Check returns its problems, or none."""

    def check(self, item: LegacyJoinPathClaim) -> list[str]: ...


@dataclass
class LegacyJoinPathClaimDescriptionLengthRule:
    max_length: int

    def check(self, item: LegacyJoinPathClaim) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyJoinPathClaimCodePrefixRule:
    prefix: str

    def check(self, item: LegacyJoinPathClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyJoinPathClaimAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: LegacyJoinPathClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is stale"]
        return []


@dataclass
class LegacyJoinPathClaimValidator:
    """Runs every rule of a legacy join path claim."""

    rules: list[LegacyJoinPathClaimRule]

    def validate(self, item: LegacyJoinPathClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyJoinPathClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyJoinPathClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_join_path_claim_validator() -> LegacyJoinPathClaimValidator:
    return LegacyJoinPathClaimValidator(
        rules=[LegacyJoinPathClaimDescriptionLengthRule(max_length=32), LegacyJoinPathClaimCodePrefixRule(prefix="ACM"), LegacyJoinPathClaimAllowedDescriptionRule(allowed=[])],
    )


class LegacyJoinPathClaimStore(Protocol):
    """Keeps legacy join path claims by code."""

    def find(self, code: str) -> LegacyJoinPathClaim | None: ...

    def save(self, item: LegacyJoinPathClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyJoinPathClaim]: ...


@dataclass
class MemoryLegacyJoinPathClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyJoinPathClaim]
    order: list[str]

    def find(self, code: str) -> LegacyJoinPathClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyJoinPathClaim) -> None:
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

    def list(self) -> list[LegacyJoinPathClaim]:
        out: list[LegacyJoinPathClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_join_path_claim_store() -> LegacyJoinPathClaimStore:
    return MemoryLegacyJoinPathClaimStore(items={}, order=[])


@dataclass
class CachedLegacyJoinPathClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyJoinPathClaimStore
    entries: dict[str, LegacyJoinPathClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyJoinPathClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyJoinPathClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyJoinPathClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyJoinPathClaim]:
        return self.inner.list()


def new_cached_legacy_join_path_claim_store(
    inner: MemoryLegacyJoinPathClaimStore,
    ttl: int,
    clock: Clock,
) -> LegacyJoinPathClaimStore:
    return CachedLegacyJoinPathClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyJoinPathClaimQuery:
    """Selects legacy join path claims. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyJoinPathClaim) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyJoinPathClaim]) -> list[LegacyJoinPathClaim]:
        matched: list[LegacyJoinPathClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_join_path_claims(
    store: LegacyJoinPathClaimStore,
    query: LegacyJoinPathClaimQuery,
) -> list[LegacyJoinPathClaim]:
    return query.apply(store.list())


@dataclass
class LegacyJoinPathClaimWorkflow:
    """Moves legacy join path claims through their life cycle and keeps a journal of what it did."""

    store: LegacyJoinPathClaimStore
    validator: LegacyJoinPathClaimValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy join path claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyJoinPathClaimStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy join path claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyJoinPathClaimStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_join_path_claim_workflow(
    store: LegacyJoinPathClaimStore,
    clock: Clock,
) -> LegacyJoinPathClaimWorkflow:
    return LegacyJoinPathClaimWorkflow(
        store=store,
        validator=default_legacy_join_path_claim_validator(),
        clock=clock,
        journal=[],
    )


def probe_legacy_join_path_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-join-path-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_join_path_claim_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_primary_cache_entry_tiers_for_claim(items: list[PrimaryCacheEntryTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_legacy_join_path_claims_from_tier(items: list[PrimaryCacheEntryTier]) -> list[LegacyJoinPathClaim]:
    out: list[LegacyJoinPathClaim] = []
    for item in items:
        derived = new_legacy_join_path_claim(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def rank_legacy_join_path_claim(item: LegacyJoinPathClaim) -> str:
    return normalize_adaptive_cache_entry_proposal_code(item.code)


def summarize_manual_view_thresholds_for_claim(items: list[ManualViewThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_legacy_join_path_claims_from_threshold(items: list[ManualViewThreshold]) -> list[LegacyJoinPathClaim]:
    out: list[LegacyJoinPathClaim] = []
    for item in items:
        derived = new_legacy_join_path_claim(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_legacy_join_path_claim(item: LegacyJoinPathClaim) -> str:
    return classify_lenient_view_milestone(item.measured_value())
