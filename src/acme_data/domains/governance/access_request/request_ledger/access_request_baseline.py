"""Access request baselines: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class AccessRequestBaselineStatus(StrEnum):
    """Where a access request baseline is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AccessRequestBaseline:
    """One access request baseline, with what the planners need to act on it."""

    code: str
    label: str
    job_id: str
    retries: int
    revision: int
    bytes_scanned: int
    active: bool
    sequence: int
    partition: str
    status: AccessRequestBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestBaselineStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestBaselineStatus) -> bool:
        match self.status:
            case AccessRequestBaselineStatus.OPEN:
                match next_:
                    case AccessRequestBaselineStatus.REOPENED | AccessRequestBaselineStatus.ARCHIVED:
                        return True
                return False
            case AccessRequestBaselineStatus.IN_REVIEW:
                return next_ == AccessRequestBaselineStatus.RESOLVED or next_ == AccessRequestBaselineStatus.ARCHIVED
            case AccessRequestBaselineStatus.RESOLVED:
                match next_:
                    case AccessRequestBaselineStatus.REOPENED | AccessRequestBaselineStatus.ARCHIVED:
                        return True
                return False
            case AccessRequestBaselineStatus.REOPENED:
                return next_ == AccessRequestBaselineStatus.ARCHIVED
        return False

    def move_to(self, next_: AccessRequestBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_load(self) -> float:
        return round(float(self.retries) + float(self.sequence), 2)

    def copy(self) -> AccessRequestBaseline:
        return AccessRequestBaseline(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            retries=self.retries,
            revision=self.revision,
            bytes_scanned=self.bytes_scanned,
            active=self.active,
            sequence=self.sequence,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_access_request_baseline(code: str, label: str) -> AccessRequestBaseline:
    """Starts a access request baseline in status open."""
    return AccessRequestBaseline(
        code=code,
        label=label,
        job_id="",
        retries=0,
        revision=0,
        bytes_scanned=0,
        active=False,
        sequence=0,
        partition="",
        status=AccessRequestBaselineStatus.OPEN,
    )


class AccessRequestBaselineRule(Protocol):
    """A rule a access request baseline must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestBaseline) -> list[str]: ...


@dataclass
class AccessRequestBaselinePartitionLengthRule:
    max_length: int

    def check(self, item: AccessRequestBaseline) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestBaselineRequiredPartitionRule:
    message: str

    def check(self, item: AccessRequestBaseline) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestBaselineRequiredLabelRule:
    message: str

    def check(self, item: AccessRequestBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestBaselineActiveGuardRule:
    limit: int

    def check(self, item: AccessRequestBaseline) -> list[str]:
        if item.active and item.retries > self.limit:
            return [f"retries {item.retries} exceeds {self.limit} while active"]
        return []


@dataclass
class AccessRequestBaselineCodePrefixRule:
    prefix: str

    def check(self, item: AccessRequestBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AccessRequestBaselineRetriesRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestBaseline) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class AccessRequestBaselineValidator:
    """Runs every rule of a access request baseline."""

    rules: list[AccessRequestBaselineRule]

    def validate(self, item: AccessRequestBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AccessRequestBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_baseline_validator() -> AccessRequestBaselineValidator:
    return AccessRequestBaselineValidator(
        rules=[AccessRequestBaselinePartitionLengthRule(max_length=3600), AccessRequestBaselineRequiredPartitionRule(message="access request baseline needs this field"), AccessRequestBaselineRequiredLabelRule(message="access request baseline needs this field"), AccessRequestBaselineActiveGuardRule(limit=86400), AccessRequestBaselineCodePrefixRule(prefix="REF"), AccessRequestBaselineRetriesRangeRule(min=16, max=3600)],
    )


class AccessRequestBaselineStore(Protocol):
    """Keeps access request baselines by code."""

    def find(self, code: str) -> AccessRequestBaseline | None: ...

    def save(self, item: AccessRequestBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestBaseline]: ...


@dataclass
class MemoryAccessRequestBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestBaseline]
    order: list[str]

    def find(self, code: str) -> AccessRequestBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestBaseline) -> None:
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

    def list(self) -> list[AccessRequestBaseline]:
        out: list[AccessRequestBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_baseline_store() -> AccessRequestBaselineStore:
    return MemoryAccessRequestBaselineStore(items={}, order=[])


@dataclass
class CachedAccessRequestBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestBaselineStore
    entries: dict[str, AccessRequestBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestBaseline]:
        return self.inner.list()


def new_cached_access_request_baseline_store(
    inner: MemoryAccessRequestBaselineStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestBaselineStore:
    return CachedAccessRequestBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestBaselineQuery:
    """Selects access request baselines. Empty fields match all."""

    label: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestBaseline) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestBaseline]) -> list[AccessRequestBaseline]:
        matched: list[AccessRequestBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_baselines(
    store: AccessRequestBaselineStore,
    query: AccessRequestBaselineQuery,
) -> list[AccessRequestBaseline]:
    return query.apply(store.list())


def access_request_baseline_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def access_request_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def normalize_access_request_baseline_code(code: str) -> str:
    """Puts a access request baseline code in its canonical ARB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARB-"):
        return clean
    return f"ARB-{clean.replace(' ', '-')}"
