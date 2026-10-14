"""Tag policy manifests: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class TagPolicyManifestStatus(StrEnum):
    """Where a tag policy manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TagPolicyManifest:
    """A tag policy manifest. Its code is unique within a tenant."""

    code: str
    label: str
    duration_minutes: int
    batch_size: int
    cost: float
    approved: bool
    bytes_scanned: int
    name: str
    status: TagPolicyManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyManifestStatus) -> bool:
        match self.status:
            case TagPolicyManifestStatus.PLANNED:
                match next_:
                    case TagPolicyManifestStatus.COMPLETED:
                        return True
                return False
            case TagPolicyManifestStatus.SCHEDULED:
                match next_:
                    case TagPolicyManifestStatus.IN_PROGRESS | TagPolicyManifestStatus.COMPLETED:
                        return True
                return False
            case TagPolicyManifestStatus.IN_PROGRESS:
                return next_ == TagPolicyManifestStatus.COMPLETED
            case TagPolicyManifestStatus.COMPLETED:
                return next_ == TagPolicyManifestStatus.CANCELLED
        return False

    def move_to(self, next_: TagPolicyManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'tag policy manifest'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.batch_size) * float(self.bytes_scanned), 2)

    def copy(self) -> TagPolicyManifest:
        return TagPolicyManifest(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            batch_size=self.batch_size,
            cost=self.cost,
            approved=self.approved,
            bytes_scanned=self.bytes_scanned,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tag_policy_manifest(code: str, label: str) -> TagPolicyManifest:
    """Starts a tag policy manifest in status planned."""
    return TagPolicyManifest(
        code=code,
        label=label,
        duration_minutes=0,
        batch_size=0,
        cost=0.0,
        approved=False,
        bytes_scanned=0,
        name="",
        status=TagPolicyManifestStatus.PLANNED,
    )


class TagPolicyManifestRule(Protocol):
    """A rule a tag policy manifest must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyManifest) -> list[str]: ...


@dataclass
class TagPolicyManifestBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyManifest) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyManifestCodePrefixRule:
    prefix: str

    def check(self, item: TagPolicyManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TagPolicyManifestApprovedGuardRule:
    limit: int

    def check(self, item: TagPolicyManifest) -> list[str]:
        if item.approved and item.duration_minutes > self.limit:
            return [f"duration minutes {item.duration_minutes} exceeds {self.limit} while approved"]
        return []


@dataclass
class TagPolicyManifestRequiredNameRule:
    message: str

    def check(self, item: TagPolicyManifest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyManifestRequiredLabelRule:
    message: str

    def check(self, item: TagPolicyManifest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyManifestCostRangeRule:
    min: float
    max: float

    def check(self, item: TagPolicyManifest) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyManifestValidator:
    """Runs every rule of a tag policy manifest."""

    rules: list[TagPolicyManifestRule]

    def validate(self, item: TagPolicyManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_manifest_validator() -> TagPolicyManifestValidator:
    return TagPolicyManifestValidator(
        rules=[TagPolicyManifestBytesScannedRangeRule(min=1000, max=86400), TagPolicyManifestCodePrefixRule(prefix="X"), TagPolicyManifestApprovedGuardRule(limit=3600), TagPolicyManifestRequiredNameRule(message="tag policy manifest needs this field"), TagPolicyManifestRequiredLabelRule(message="tag policy manifest needs an entry"), TagPolicyManifestCostRangeRule(min=3.1, max=2726.9)],
    )


class TagPolicyManifestStore(Protocol):
    """Keeps tag policy manifests by code."""

    def find(self, code: str) -> TagPolicyManifest | None: ...

    def save(self, item: TagPolicyManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyManifest]: ...


@dataclass
class MemoryTagPolicyManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyManifest]
    order: list[str]

    def find(self, code: str) -> TagPolicyManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyManifest) -> None:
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

    def list(self) -> list[TagPolicyManifest]:
        out: list[TagPolicyManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_manifest_store() -> TagPolicyManifestStore:
    return MemoryTagPolicyManifestStore(items={}, order=[])


@dataclass
class CachedTagPolicyManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyManifestStore
    entries: dict[str, TagPolicyManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyManifest]:
        return self.inner.list()


def new_cached_tag_policy_manifest_store(
    inner: MemoryTagPolicyManifestStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyManifestStore:
    return CachedTagPolicyManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyManifestQuery:
    """Selects tag policy manifests. Empty fields match all."""

    label: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyManifest]) -> list[TagPolicyManifest]:
        matched: list[TagPolicyManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_manifests(
    store: TagPolicyManifestStore,
    query: TagPolicyManifestQuery,
) -> list[TagPolicyManifest]:
    return query.apply(store.list())


class TagPolicyManifestAdjuster(Protocol):
    """One step of the tag policy manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyManifest, value: float) -> float: ...


@dataclass
class MinimumTagPolicyManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TagPolicyManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentTagPolicyManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TagPolicyManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedTagPolicyManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TagPolicyManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTagPolicyManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TagPolicyManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapTagPolicyManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TagPolicyManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TagPolicyManifestEngine:
    """Runs the tag policy manifest steps in order and keeps a trace of each."""

    steps: list[TagPolicyManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TagPolicyManifest) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TagPolicyManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tag_policy_manifest_engine(flags: Registry) -> TagPolicyManifestEngine:
    return TagPolicyManifestEngine(
        steps=[MinimumTagPolicyManifestAdjuster(minimum=43.7), PercentTagPolicyManifestAdjuster(percent=3.7), FlaggedTagPolicyManifestAdjuster(flags=flags, flag="tag-policy-manifest-tiered", percent=9.1), TieredTagPolicyManifestAdjuster(bounds=[7913.0, 7980.0], rates=[1.08, 0.91]), CapTagPolicyManifestAdjuster(cap=6774.0)],
        trace=[],
        floor=1.7,
        ceiling=61299.9,
    )


@dataclass
class TagPolicyManifestManager:
    """Moves tag policy manifests through their life cycle and keeps a journal of what it did."""

    store: TagPolicyManifestStore
    validator: TagPolicyManifestValidator
    clock: Clock
    journal: list[str]
    engine: TagPolicyManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicyManifestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicyManifestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy manifest {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_tag_policy_manifest_manager(
    store: TagPolicyManifestStore,
    clock: Clock,
    flags: Registry,
) -> TagPolicyManifestManager:
    return TagPolicyManifestManager(
        store=store,
        validator=default_tag_policy_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_tag_policy_manifest_engine(flags),
    )


def normalize_tag_policy_manifest_code(code: str) -> str:
    """Puts a tag policy manifest code in its canonical TPM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TPM-"):
        return clean
    return f"TPM-{clean.replace(' ', '-')}"


def merge_tag_policy_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_tag_policy_manifest(score: float) -> str:
    """Names the band a tag policy manifest score falls in."""
    if score < 24.1:
        return "minimal"
    if score < 48.8:
        return "watch"
    return "elevated"


def tag_policy_manifest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
