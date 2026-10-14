"""Primary variant estimates: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryVariantEstimateStatus(StrEnum):
    """Where a primary variant estimate is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryVariantEstimate:
    """One primary variant estimate, with what the planners need to act on it."""

    code: str
    title: str
    created_at: int
    partition: str
    region: str
    retries: int
    starts_at: int
    ends_at: int
    freshness_hours: int
    name: str
    status: PrimaryVariantEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryVariantEstimateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryVariantEstimateStatus) -> bool:
        match self.status:
            case PrimaryVariantEstimateStatus.IDLE:
                return next_ == PrimaryVariantEstimateStatus.READY
            case PrimaryVariantEstimateStatus.WARMING:
                match next_:
                    case PrimaryVariantEstimateStatus.DRAINING:
                        return True
                return False
            case PrimaryVariantEstimateStatus.READY:
                match next_:
                    case PrimaryVariantEstimateStatus.STOPPED:
                        return True
                return False
            case PrimaryVariantEstimateStatus.DRAINING:
                match next_:
                    case PrimaryVariantEstimateStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryVariantEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary variant estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'primary variant estimate'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.starts_at) * float(self.ends_at), 2)

    def copy(self) -> PrimaryVariantEstimate:
        return PrimaryVariantEstimate(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            partition=self.partition,
            region=self.region,
            retries=self.retries,
            starts_at=self.starts_at,
            ends_at=self.ends_at,
            freshness_hours=self.freshness_hours,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_primary_variant_estimate(code: str, title: str) -> PrimaryVariantEstimate:
    """Starts a primary variant estimate in status idle."""
    return PrimaryVariantEstimate(
        code=code,
        title=title,
        created_at=0,
        partition="",
        region="",
        retries=0,
        starts_at=0,
        ends_at=0,
        freshness_hours=0,
        name="",
        status=PrimaryVariantEstimateStatus.IDLE,
    )


class PrimaryVariantEstimateRule(Protocol):
    """A rule a primary variant estimate must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryVariantEstimate) -> list[str]: ...


@dataclass
class PrimaryVariantEstimateEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryVariantEstimate) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryVariantEstimatePartitionLengthRule:
    max_length: int

    def check(self, item: PrimaryVariantEstimate) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryVariantEstimateCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryVariantEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryVariantEstimateRequiredRegionRule:
    message: str

    def check(self, item: PrimaryVariantEstimate) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryVariantEstimateCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryVariantEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryVariantEstimateWindowRule:
    max_span: int

    def check(self, item: PrimaryVariantEstimate) -> list[str]:
        if item.starts_at > item.ends_at:
            return ["starts at is after ends at"]
        if self.max_span > 0 and item.ends_at - item.starts_at > self.max_span:
            return [f"spans more than {self.max_span} seconds"]
        return []


@dataclass
class PrimaryVariantEstimateValidator:
    """Runs every rule of a primary variant estimate."""

    rules: list[PrimaryVariantEstimateRule]

    def validate(self, item: PrimaryVariantEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryVariantEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryVariantEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_variant_estimate_validator() -> PrimaryVariantEstimateValidator:
    return PrimaryVariantEstimateValidator(
        rules=[PrimaryVariantEstimateEndsAtRangeRule(min=32, max=120), PrimaryVariantEstimatePartitionLengthRule(max_length=1000), PrimaryVariantEstimateCodePrefixRule(prefix="Q"), PrimaryVariantEstimateRequiredRegionRule(message="primary variant estimate needs an entry"), PrimaryVariantEstimateCodeLengthRule(max_length=86400), PrimaryVariantEstimateWindowRule(max_span=64)],
    )


class PrimaryVariantEstimateStore(Protocol):
    """Keeps primary variant estimates by code."""

    def find(self, code: str) -> PrimaryVariantEstimate | None: ...

    def save(self, item: PrimaryVariantEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryVariantEstimate]: ...


@dataclass
class MemoryPrimaryVariantEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryVariantEstimate]
    order: list[str]

    def find(self, code: str) -> PrimaryVariantEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryVariantEstimate) -> None:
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

    def list(self) -> list[PrimaryVariantEstimate]:
        out: list[PrimaryVariantEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_variant_estimate_store() -> PrimaryVariantEstimateStore:
    return MemoryPrimaryVariantEstimateStore(items={}, order=[])


@dataclass
class CachedPrimaryVariantEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryVariantEstimateStore
    entries: dict[str, PrimaryVariantEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryVariantEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryVariantEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryVariantEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryVariantEstimate]:
        return self.inner.list()


def new_cached_primary_variant_estimate_store(
    inner: MemoryPrimaryVariantEstimateStore,
    ttl: int,
    clock: Clock,
) -> PrimaryVariantEstimateStore:
    return CachedPrimaryVariantEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryVariantEstimateQuery:
    """Selects primary variant estimates. Empty fields match all."""

    region: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryVariantEstimate) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryVariantEstimate]) -> list[PrimaryVariantEstimate]:
        matched: list[PrimaryVariantEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_variant_estimates(
    store: PrimaryVariantEstimateStore,
    query: PrimaryVariantEstimateQuery,
) -> list[PrimaryVariantEstimate]:
    return query.apply(store.list())


@dataclass
class PrimaryVariantEstimateWorkflow:
    """Moves primary variant estimates through their life cycle and keeps a journal of what it did."""

    store: PrimaryVariantEstimateStore
    validator: PrimaryVariantEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary variant estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryVariantEstimateStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary variant estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryVariantEstimateStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_variant_estimate_workflow(
    store: PrimaryVariantEstimateStore,
    clock: Clock,
) -> PrimaryVariantEstimateWorkflow:
    return PrimaryVariantEstimateWorkflow(
        store=store,
        validator=default_primary_variant_estimate_validator(),
        clock=clock,
        journal=[],
    )


def probe_primary_variant_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-variant-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_primary_variant_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_variant_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def normalize_primary_variant_estimate_code(code: str) -> str:
    """Puts a primary variant estimate code in its canonical PVE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PVE-"):
        return clean
    return f"PVE-{clean.replace(' ', '-')}"
