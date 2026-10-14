"""Default experiment manifests: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultExperimentManifestStatus(StrEnum):
    """Where a default experiment manifest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultExperimentManifest:
    """A default experiment manifest as the experiment team keeps it."""

    code: str
    name: str
    visible: bool
    description: str
    contact_email: str
    expires_at: int
    limit: int
    partition: str
    unit: str
    pinned: bool
    status: DefaultExperimentManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultExperimentManifestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultExperimentManifestStatus) -> bool:
        match self.status:
            case DefaultExperimentManifestStatus.NEW:
                return next_ == DefaultExperimentManifestStatus.QUEUED or next_ == DefaultExperimentManifestStatus.FAILED
            case DefaultExperimentManifestStatus.QUEUED:
                match next_:
                    case DefaultExperimentManifestStatus.RUNNING:
                        return True
                return False
            case DefaultExperimentManifestStatus.RUNNING:
                return next_ == DefaultExperimentManifestStatus.DONE
            case DefaultExperimentManifestStatus.DONE:
                match next_:
                    case DefaultExperimentManifestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultExperimentManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default experiment manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'default experiment manifest'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.expires_at) - float(self.limit), 2)

    def copy(self) -> DefaultExperimentManifest:
        return DefaultExperimentManifest(
            code=self.code,
            name=self.name,
            visible=self.visible,
            description=self.description,
            contact_email=self.contact_email,
            expires_at=self.expires_at,
            limit=self.limit,
            partition=self.partition,
            unit=self.unit,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_default_experiment_manifest(code: str, name: str) -> DefaultExperimentManifest:
    """Starts a default experiment manifest in status new."""
    return DefaultExperimentManifest(
        code=code,
        name=name,
        visible=False,
        description="",
        contact_email="",
        expires_at=0,
        limit=0,
        partition="",
        unit="",
        pinned=False,
        status=DefaultExperimentManifestStatus.NEW,
    )


class DefaultExperimentManifestRule(Protocol):
    """A rule a default experiment manifest must pass. Check returns its problems, or none."""

    def check(self, item: DefaultExperimentManifest) -> list[str]: ...


@dataclass
class DefaultExperimentManifestNameLengthRule:
    max_length: int

    def check(self, item: DefaultExperimentManifest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExperimentManifestDescriptionLengthRule:
    max_length: int

    def check(self, item: DefaultExperimentManifest) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExperimentManifestCodePrefixRule:
    prefix: str

    def check(self, item: DefaultExperimentManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultExperimentManifestVisibleGuardRule:
    limit: int

    def check(self, item: DefaultExperimentManifest) -> list[str]:
        if item.visible and item.expires_at > self.limit:
            return [f"expires at {item.expires_at} exceeds {self.limit} while visible"]
        return []


@dataclass
class DefaultExperimentManifestContactEmailLengthRule:
    max_length: int

    def check(self, item: DefaultExperimentManifest) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExperimentManifestValidator:
    """Runs every rule of a default experiment manifest."""

    rules: list[DefaultExperimentManifestRule]

    def validate(self, item: DefaultExperimentManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultExperimentManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultExperimentManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_experiment_manifest_validator() -> DefaultExperimentManifestValidator:
    return DefaultExperimentManifestValidator(
        rules=[DefaultExperimentManifestNameLengthRule(max_length=255), DefaultExperimentManifestDescriptionLengthRule(max_length=120), DefaultExperimentManifestCodePrefixRule(prefix="Q"), DefaultExperimentManifestVisibleGuardRule(limit=32), DefaultExperimentManifestContactEmailLengthRule(max_length=3600)],
    )


class DefaultExperimentManifestStore(Protocol):
    """Keeps default experiment manifests by code."""

    def find(self, code: str) -> DefaultExperimentManifest | None: ...

    def save(self, item: DefaultExperimentManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultExperimentManifest]: ...


@dataclass
class MemoryDefaultExperimentManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultExperimentManifest]
    order: list[str]

    def find(self, code: str) -> DefaultExperimentManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultExperimentManifest) -> None:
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

    def list(self) -> list[DefaultExperimentManifest]:
        out: list[DefaultExperimentManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_experiment_manifest_store() -> DefaultExperimentManifestStore:
    return MemoryDefaultExperimentManifestStore(items={}, order=[])


@dataclass
class CachedDefaultExperimentManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultExperimentManifestStore
    entries: dict[str, DefaultExperimentManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultExperimentManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultExperimentManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultExperimentManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultExperimentManifest]:
        return self.inner.list()


def new_cached_default_experiment_manifest_store(
    inner: MemoryDefaultExperimentManifestStore,
    ttl: int,
    clock: Clock,
) -> DefaultExperimentManifestStore:
    return CachedDefaultExperimentManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultExperimentManifestQuery:
    """Selects default experiment manifests. Empty fields match all."""

    unit: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultExperimentManifest) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultExperimentManifest]) -> list[DefaultExperimentManifest]:
        matched: list[DefaultExperimentManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_experiment_manifests(
    store: DefaultExperimentManifestStore,
    query: DefaultExperimentManifestQuery,
) -> list[DefaultExperimentManifest]:
    return query.apply(store.list())


@dataclass
class DefaultExperimentManifestReport:
    """Totals of default experiment manifests by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_default_experiment_manifest_report(
    title: str,
    items: list[DefaultExperimentManifest],
    clock: Clock,
) -> DefaultExperimentManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return DefaultExperimentManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultExperimentManifestDesk:
    """Moves default experiment manifests through their life cycle and keeps a journal of what it did."""

    store: DefaultExperimentManifestStore
    validator: DefaultExperimentManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default experiment manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultExperimentManifestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default experiment manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultExperimentManifestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_default_experiment_manifest_desk(
    store: DefaultExperimentManifestStore,
    clock: Clock,
) -> DefaultExperimentManifestDesk:
    return DefaultExperimentManifestDesk(
        store=store,
        validator=default_default_experiment_manifest_validator(),
        clock=clock,
        journal=[],
    )


def probe_default_experiment_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-experiment-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_default_experiment_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_experiment_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_experiment_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
