"""Scheduled evaluation digests: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ScheduledEvaluationDigestStatus(StrEnum):
    """Where a scheduled evaluation digest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledEvaluationDigest:
    """A scheduled evaluation digest. Its code is unique within a tenant."""

    code: str
    title: str
    partition: str
    job_id: str
    locale: str
    freshness_hours: int
    starts_at: int
    column: str
    attributes: dict[str, str]
    version: int
    status: ScheduledEvaluationDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledEvaluationDigestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledEvaluationDigestStatus) -> bool:
        match self.status:
            case ScheduledEvaluationDigestStatus.IDLE:
                match next_:
                    case ScheduledEvaluationDigestStatus.READY | ScheduledEvaluationDigestStatus.STOPPED:
                        return True
                return False
            case ScheduledEvaluationDigestStatus.WARMING:
                match next_:
                    case ScheduledEvaluationDigestStatus.READY:
                        return True
                return False
            case ScheduledEvaluationDigestStatus.READY:
                match next_:
                    case ScheduledEvaluationDigestStatus.DRAINING:
                        return True
                return False
            case ScheduledEvaluationDigestStatus.DRAINING:
                match next_:
                    case ScheduledEvaluationDigestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledEvaluationDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled evaluation digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_volume(self) -> float:
        return round(float(self.version) * float(self.freshness_hours), 2)

    def copy(self) -> ScheduledEvaluationDigest:
        return ScheduledEvaluationDigest(
            code=self.code,
            title=self.title,
            partition=self.partition,
            job_id=self.job_id,
            locale=self.locale,
            freshness_hours=self.freshness_hours,
            starts_at=self.starts_at,
            column=self.column,
            attributes=self.attributes,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_scheduled_evaluation_digest(code: str, title: str) -> ScheduledEvaluationDigest:
    """Starts a scheduled evaluation digest in status idle."""
    return ScheduledEvaluationDigest(
        code=code,
        title=title,
        partition="",
        job_id="",
        locale="",
        freshness_hours=0,
        starts_at=0,
        column="",
        attributes={},
        version=0,
        status=ScheduledEvaluationDigestStatus.IDLE,
    )


class ScheduledEvaluationDigestRule(Protocol):
    """A rule a scheduled evaluation digest must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledEvaluationDigest) -> list[str]: ...


@dataclass
class ScheduledEvaluationDigestPartitionLengthRule:
    max_length: int

    def check(self, item: ScheduledEvaluationDigest) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledEvaluationDigestRequiredPartitionRule:
    message: str

    def check(self, item: ScheduledEvaluationDigest) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledEvaluationDigestCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledEvaluationDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledEvaluationDigestFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledEvaluationDigest) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class ScheduledEvaluationDigestVersionRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledEvaluationDigest) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class ScheduledEvaluationDigestJobIdLengthRule:
    max_length: int

    def check(self, item: ScheduledEvaluationDigest) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledEvaluationDigestValidator:
    """Runs every rule of a scheduled evaluation digest."""

    rules: list[ScheduledEvaluationDigestRule]

    def validate(self, item: ScheduledEvaluationDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledEvaluationDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledEvaluationDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_evaluation_digest_validator() -> ScheduledEvaluationDigestValidator:
    return ScheduledEvaluationDigestValidator(
        rules=[ScheduledEvaluationDigestPartitionLengthRule(max_length=16), ScheduledEvaluationDigestRequiredPartitionRule(message="scheduled evaluation digest needs a value"), ScheduledEvaluationDigestCodeLengthRule(max_length=120), ScheduledEvaluationDigestFreshnessHoursRangeRule(min=16, max=120), ScheduledEvaluationDigestVersionRangeRule(min=16, max=64), ScheduledEvaluationDigestJobIdLengthRule(max_length=80)],
    )


class ScheduledEvaluationDigestStore(Protocol):
    """Keeps scheduled evaluation digests by code."""

    def find(self, code: str) -> ScheduledEvaluationDigest | None: ...

    def save(self, item: ScheduledEvaluationDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledEvaluationDigest]: ...


@dataclass
class MemoryScheduledEvaluationDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledEvaluationDigest]
    order: list[str]

    def find(self, code: str) -> ScheduledEvaluationDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledEvaluationDigest) -> None:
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

    def list(self) -> list[ScheduledEvaluationDigest]:
        out: list[ScheduledEvaluationDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_evaluation_digest_store() -> ScheduledEvaluationDigestStore:
    return MemoryScheduledEvaluationDigestStore(items={}, order=[])


@dataclass
class CachedScheduledEvaluationDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledEvaluationDigestStore
    entries: dict[str, ScheduledEvaluationDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledEvaluationDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledEvaluationDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledEvaluationDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledEvaluationDigest]:
        return self.inner.list()


def new_cached_scheduled_evaluation_digest_store(
    inner: MemoryScheduledEvaluationDigestStore,
    ttl: int,
    clock: Clock,
) -> ScheduledEvaluationDigestStore:
    return CachedScheduledEvaluationDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledEvaluationDigestQuery:
    """Selects scheduled evaluation digests. Empty fields match all."""

    locale: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledEvaluationDigest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledEvaluationDigest]) -> list[ScheduledEvaluationDigest]:
        matched: list[ScheduledEvaluationDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_evaluation_digests(
    store: ScheduledEvaluationDigestStore,
    query: ScheduledEvaluationDigestQuery,
) -> list[ScheduledEvaluationDigest]:
    return query.apply(store.list())


@dataclass
class ScheduledEvaluationDigestView:
    """How screens and exports show a scheduled evaluation digest."""

    code: str
    title_text: str
    partition: str
    job_id_text: str
    locale: str
    freshness_hours: str
    starts_at: str
    column: str
    version: str
    status_label: str


def to_scheduled_evaluation_digest_view(item: ScheduledEvaluationDigest) -> ScheduledEvaluationDigestView:
    return ScheduledEvaluationDigestView(
        code=truncate(item.code, 64),
        title_text=item.title,
        partition=item.partition,
        job_id_text=truncate(item.job_id, 120),
        locale=item.locale,
        freshness_hours=str(item.freshness_hours),
        starts_at=str(item.starts_at),
        column=truncate(item.column, 40),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_evaluation_digest_views(
    items: list[ScheduledEvaluationDigest],
) -> list[ScheduledEvaluationDigestView]:
    views: list[ScheduledEvaluationDigestView] = []
    for item in items:
        views.append(to_scheduled_evaluation_digest_view(item))
    return views


def sum_scheduled_evaluation_digest_view(view: ScheduledEvaluationDigestView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_starts_at = int(view.starts_at)
    parsed_version = int(view.version)
    return float(parsed_freshness_hours) + float(parsed_starts_at) + float(parsed_version)


@dataclass
class ScheduledEvaluationDigestWorkflow:
    """Moves scheduled evaluation digests through their life cycle and keeps a journal of what it did."""

    store: ScheduledEvaluationDigestStore
    validator: ScheduledEvaluationDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled evaluation digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledEvaluationDigestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled evaluation digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledEvaluationDigestStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_scheduled_evaluation_digest_workflow(
    store: ScheduledEvaluationDigestStore,
    clock: Clock,
) -> ScheduledEvaluationDigestWorkflow:
    return ScheduledEvaluationDigestWorkflow(
        store=store,
        validator=default_scheduled_evaluation_digest_validator(),
        clock=clock,
        journal=[],
    )


def scheduled_evaluation_digest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_scheduled_evaluation_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_scheduled_evaluation_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-evaluation-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
