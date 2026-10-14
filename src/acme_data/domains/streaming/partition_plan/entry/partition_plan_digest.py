"""Partition plan digests: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PartitionPlanDigestStatus(StrEnum):
    """Where a partition plan digest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PartitionPlanDigest:
    """One partition plan digest, with what the planners need to act on it."""

    code: str
    title: str
    threshold: float
    region: str
    amount: float
    pinned: bool
    status: PartitionPlanDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanDigestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanDigestStatus) -> bool:
        match self.status:
            case PartitionPlanDigestStatus.PROPOSED:
                return next_ == PartitionPlanDigestStatus.REJECTED or next_ == PartitionPlanDigestStatus.WITHDRAWN
            case PartitionPlanDigestStatus.APPROVED:
                match next_:
                    case PartitionPlanDigestStatus.REJECTED | PartitionPlanDigestStatus.WITHDRAWN:
                        return True
                return False
            case PartitionPlanDigestStatus.REJECTED:
                return next_ == PartitionPlanDigestStatus.WITHDRAWN
        return False

    def move_to(self, next_: PartitionPlanDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'partition plan digest'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.amount - self.threshold, 2)

    def copy(self) -> PartitionPlanDigest:
        return PartitionPlanDigest(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            region=self.region,
            amount=self.amount,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_partition_plan_digest(code: str, title: str) -> PartitionPlanDigest:
    """Starts a partition plan digest in status proposed."""
    return PartitionPlanDigest(
        code=code,
        title=title,
        threshold=0.0,
        region="",
        amount=0.0,
        pinned=False,
        status=PartitionPlanDigestStatus.PROPOSED,
    )


class PartitionPlanDigestRule(Protocol):
    """A rule a partition plan digest must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanDigest) -> list[str]: ...


@dataclass
class PartitionPlanDigestThresholdRangeRule:
    min: float
    max: float

    def check(self, item: PartitionPlanDigest) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanDigestCodePrefixRule:
    prefix: str

    def check(self, item: PartitionPlanDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PartitionPlanDigestRequiredTitleRule:
    message: str

    def check(self, item: PartitionPlanDigest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanDigestValidator:
    """Runs every rule of a partition plan digest."""

    rules: list[PartitionPlanDigestRule]

    def validate(self, item: PartitionPlanDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_digest_validator() -> PartitionPlanDigestValidator:
    return PartitionPlanDigestValidator(
        rules=[PartitionPlanDigestThresholdRangeRule(min=1.0, max=374.5), PartitionPlanDigestCodePrefixRule(prefix="OPS"), PartitionPlanDigestRequiredTitleRule(message="partition plan digest needs a value")],
    )


class PartitionPlanDigestStore(Protocol):
    """Keeps partition plan digests by code."""

    def find(self, code: str) -> PartitionPlanDigest | None: ...

    def save(self, item: PartitionPlanDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanDigest]: ...


@dataclass
class MemoryPartitionPlanDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanDigest]
    order: list[str]

    def find(self, code: str) -> PartitionPlanDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanDigest) -> None:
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

    def list(self) -> list[PartitionPlanDigest]:
        out: list[PartitionPlanDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_digest_store() -> PartitionPlanDigestStore:
    return MemoryPartitionPlanDigestStore(items={}, order=[])


@dataclass
class CachedPartitionPlanDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanDigestStore
    entries: dict[str, PartitionPlanDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanDigest]:
        return self.inner.list()


def new_cached_partition_plan_digest_store(
    inner: MemoryPartitionPlanDigestStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanDigestStore:
    return CachedPartitionPlanDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanDigestQuery:
    """Selects partition plan digests. Empty fields match all."""

    region: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanDigest) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanDigest]) -> list[PartitionPlanDigest]:
        matched: list[PartitionPlanDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_digests(
    store: PartitionPlanDigestStore,
    query: PartitionPlanDigestQuery,
) -> list[PartitionPlanDigest]:
    return query.apply(store.list())


@dataclass
class PartitionPlanDigestView:
    """How screens and exports show a partition plan digest."""

    code: str
    title: str
    threshold: str
    region: str
    amount: str
    pinned: str
    status_label: str


def to_partition_plan_digest_view(item: PartitionPlanDigest) -> PartitionPlanDigestView:
    return PartitionPlanDigestView(
        code=item.code,
        title=item.title,
        threshold=format(item.threshold, ".2f"),
        region=item.region,
        amount=format(item.amount, ".2f"),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_digest_views(items: list[PartitionPlanDigest]) -> list[PartitionPlanDigestView]:
    views: list[PartitionPlanDigestView] = []
    for item in items:
        views.append(to_partition_plan_digest_view(item))
    return views


def sum_partition_plan_digest_view(view: PartitionPlanDigestView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_amount = float(view.amount)
    return parsed_threshold + parsed_amount


@dataclass
class PartitionPlanDigestCoordinator:
    """Moves partition plan digests through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanDigestStore
    validator: PartitionPlanDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanDigestStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanDigestStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_partition_plan_digest_coordinator(
    store: PartitionPlanDigestStore,
    clock: Clock,
) -> PartitionPlanDigestCoordinator:
    return PartitionPlanDigestCoordinator(
        store=store,
        validator=default_partition_plan_digest_validator(),
        clock=clock,
        journal=[],
    )


def probe_partition_plan_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("partition-plan-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_partition_plan_digest_code(code: str) -> str:
    """Puts a partition plan digest code in its canonical PPD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPD-"):
        return clean
    return f"PPD-{clean.replace(' ', '-')}"
