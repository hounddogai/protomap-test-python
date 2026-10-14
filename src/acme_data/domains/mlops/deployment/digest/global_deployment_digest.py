"""Global deployment digests: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.mapping.feature_view_summary import normalize_feature_view_summary_code
from acme_data.domains.mlops.feature_view.mapping.lenient_feature_view_snapshot import LenientFeatureViewSnapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlobalDeploymentDigestStatus(StrEnum):
    """Where a global deployment digest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalDeploymentDigest:
    """A global deployment digest. Its code is unique within a tenant."""

    code: str
    label: str
    country: str
    dataset_id: str
    window_days: int
    ceiling: float
    reviewer: str
    phone: str
    batch_size: int
    accuracy: float
    expires_at: int
    status: GlobalDeploymentDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalDeploymentDigestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalDeploymentDigestStatus) -> bool:
        match self.status:
            case GlobalDeploymentDigestStatus.PLANNED:
                return next_ == GlobalDeploymentDigestStatus.CANCELLED
            case GlobalDeploymentDigestStatus.SCHEDULED:
                return next_ == GlobalDeploymentDigestStatus.COMPLETED
            case GlobalDeploymentDigestStatus.IN_PROGRESS:
                match next_:
                    case GlobalDeploymentDigestStatus.CANCELLED:
                        return True
                return False
            case GlobalDeploymentDigestStatus.COMPLETED:
                match next_:
                    case GlobalDeploymentDigestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalDeploymentDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global deployment digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_load(self) -> float:
        return round(self.accuracy - float(self.window_days), 2)

    def copy(self) -> GlobalDeploymentDigest:
        return GlobalDeploymentDigest(
            code=self.code,
            label=self.label,
            country=self.country,
            dataset_id=self.dataset_id,
            window_days=self.window_days,
            ceiling=self.ceiling,
            reviewer=self.reviewer,
            phone=self.phone,
            batch_size=self.batch_size,
            accuracy=self.accuracy,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_global_deployment_digest(code: str, label: str) -> GlobalDeploymentDigest:
    """Starts a global deployment digest in status planned."""
    return GlobalDeploymentDigest(
        code=code,
        label=label,
        country="",
        dataset_id="",
        window_days=0,
        ceiling=0.0,
        reviewer="",
        phone="",
        batch_size=0,
        accuracy=0.0,
        expires_at=0,
        status=GlobalDeploymentDigestStatus.PLANNED,
    )


class GlobalDeploymentDigestRule(Protocol):
    """A rule a global deployment digest must pass. Check returns its problems, or none."""

    def check(self, item: GlobalDeploymentDigest) -> list[str]: ...


@dataclass
class GlobalDeploymentDigestRequiredDatasetIdRule:
    message: str

    def check(self, item: GlobalDeploymentDigest) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDeploymentDigestRequiredLabelRule:
    message: str

    def check(self, item: GlobalDeploymentDigest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDeploymentDigestCountryLengthRule:
    max_length: int

    def check(self, item: GlobalDeploymentDigest) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDeploymentDigestRequiredCodeRule:
    message: str

    def check(self, item: GlobalDeploymentDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDeploymentDigestCodePrefixRule:
    prefix: str

    def check(self, item: GlobalDeploymentDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalDeploymentDigestValidator:
    """Runs every rule of a global deployment digest."""

    rules: list[GlobalDeploymentDigestRule]

    def validate(self, item: GlobalDeploymentDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalDeploymentDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalDeploymentDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_deployment_digest_validator() -> GlobalDeploymentDigestValidator:
    return GlobalDeploymentDigestValidator(
        rules=[GlobalDeploymentDigestRequiredDatasetIdRule(message="global deployment digest needs an entry"), GlobalDeploymentDigestRequiredLabelRule(message="global deployment digest needs an entry"), GlobalDeploymentDigestCountryLengthRule(max_length=120), GlobalDeploymentDigestRequiredCodeRule(message="global deployment digest needs a value"), GlobalDeploymentDigestCodePrefixRule(prefix="X")],
    )


class GlobalDeploymentDigestStore(Protocol):
    """Keeps global deployment digests by code."""

    def find(self, code: str) -> GlobalDeploymentDigest | None: ...

    def save(self, item: GlobalDeploymentDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalDeploymentDigest]: ...


@dataclass
class MemoryGlobalDeploymentDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalDeploymentDigest]
    order: list[str]

    def find(self, code: str) -> GlobalDeploymentDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalDeploymentDigest) -> None:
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

    def list(self) -> list[GlobalDeploymentDigest]:
        out: list[GlobalDeploymentDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_deployment_digest_store() -> GlobalDeploymentDigestStore:
    return MemoryGlobalDeploymentDigestStore(items={}, order=[])


@dataclass
class CachedGlobalDeploymentDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalDeploymentDigestStore
    entries: dict[str, GlobalDeploymentDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalDeploymentDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalDeploymentDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalDeploymentDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalDeploymentDigest]:
        return self.inner.list()


def new_cached_global_deployment_digest_store(
    inner: MemoryGlobalDeploymentDigestStore,
    ttl: int,
    clock: Clock,
) -> GlobalDeploymentDigestStore:
    return CachedGlobalDeploymentDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalDeploymentDigestQuery:
    """Selects global deployment digests. Empty fields match all."""

    country: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalDeploymentDigest) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalDeploymentDigest]) -> list[GlobalDeploymentDigest]:
        matched: list[GlobalDeploymentDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_deployment_digests(
    store: GlobalDeploymentDigestStore,
    query: GlobalDeploymentDigestQuery,
) -> list[GlobalDeploymentDigest]:
    return query.apply(store.list())


@dataclass
class GlobalDeploymentDigestDesk:
    """Moves global deployment digests through their life cycle and keeps a journal of what it did."""

    store: GlobalDeploymentDigestStore
    validator: GlobalDeploymentDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global deployment digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalDeploymentDigestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global deployment digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalDeploymentDigestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_global_deployment_digest_desk(
    store: GlobalDeploymentDigestStore,
    clock: Clock,
) -> GlobalDeploymentDigestDesk:
    return GlobalDeploymentDigestDesk(
        store=store,
        validator=default_global_deployment_digest_validator(),
        clock=clock,
        journal=[],
    )


def probe_global_deployment_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-deployment-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def global_deployment_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_lenient_feature_view_snapshots_for_digest(
    items: list[LenientFeatureViewSnapshot],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_global_deployment_digests_from_snapshot(
    items: list[LenientFeatureViewSnapshot],
) -> list[GlobalDeploymentDigest]:
    out: list[GlobalDeploymentDigest] = []
    for item in items:
        derived = new_global_deployment_digest(item.code + "-plan", item.label())
        out.append(derived)
    return out


def merge_global_deployment_digest(item: GlobalDeploymentDigest) -> str:
    return normalize_feature_view_summary_code(item.code)
