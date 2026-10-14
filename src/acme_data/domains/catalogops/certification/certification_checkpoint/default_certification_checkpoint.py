"""Default certification checkpoints: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class DefaultCertificationCheckpointStatus(StrEnum):
    """Where a default certification checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultCertificationCheckpoint:
    """The record of a default certification checkpoint and its current status."""

    code: str
    label: str
    budget: float
    checksum: str
    ratio: float
    region: str
    margin: float
    status: DefaultCertificationCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCertificationCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultCertificationCheckpointStatus) -> bool:
        match self.status:
            case DefaultCertificationCheckpointStatus.DRAFT:
                return next_ == DefaultCertificationCheckpointStatus.PENDING or next_ == DefaultCertificationCheckpointStatus.ACTIVE
            case DefaultCertificationCheckpointStatus.PENDING:
                return next_ == DefaultCertificationCheckpointStatus.CLOSED
            case DefaultCertificationCheckpointStatus.ACTIVE:
                return next_ == DefaultCertificationCheckpointStatus.SUSPENDED or next_ == DefaultCertificationCheckpointStatus.CLOSED
            case DefaultCertificationCheckpointStatus.SUSPENDED:
                return next_ == DefaultCertificationCheckpointStatus.CLOSED
        return False

    def move_to(self, next_: DefaultCertificationCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default certification checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_value(self) -> float:
        return round(self.budget + self.margin, 2)

    def copy(self) -> DefaultCertificationCheckpoint:
        return DefaultCertificationCheckpoint(
            code=self.code,
            label=self.label,
            budget=self.budget,
            checksum=self.checksum,
            ratio=self.ratio,
            region=self.region,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_certification_checkpoint(code: str, label: str) -> DefaultCertificationCheckpoint:
    """Starts a default certification checkpoint in status draft."""
    return DefaultCertificationCheckpoint(
        code=code,
        label=label,
        budget=0.0,
        checksum="",
        ratio=0.0,
        region="",
        margin=0.0,
        status=DefaultCertificationCheckpointStatus.DRAFT,
    )


class DefaultCertificationCheckpointRule(Protocol):
    """A rule a default certification checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: DefaultCertificationCheckpoint) -> list[str]: ...


@dataclass
class DefaultCertificationCheckpointRequiredChecksumRule:
    message: str

    def check(self, item: DefaultCertificationCheckpoint) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCertificationCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: DefaultCertificationCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultCertificationCheckpointRequiredLabelRule:
    message: str

    def check(self, item: DefaultCertificationCheckpoint) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCertificationCheckpointValidator:
    """Runs every rule of a default certification checkpoint."""

    rules: list[DefaultCertificationCheckpointRule]

    def validate(self, item: DefaultCertificationCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultCertificationCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultCertificationCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_certification_checkpoint_validator() -> DefaultCertificationCheckpointValidator:
    return DefaultCertificationCheckpointValidator(
        rules=[DefaultCertificationCheckpointRequiredChecksumRule(message="default certification checkpoint needs a value"), DefaultCertificationCheckpointCodeLengthRule(max_length=16), DefaultCertificationCheckpointRequiredLabelRule(message="default certification checkpoint needs an entry")],
    )


class DefaultCertificationCheckpointStore(Protocol):
    """Keeps default certification checkpoints by code."""

    def find(self, code: str) -> DefaultCertificationCheckpoint | None: ...

    def save(self, item: DefaultCertificationCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultCertificationCheckpoint]: ...


@dataclass
class MemoryDefaultCertificationCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultCertificationCheckpoint]
    order: list[str]

    def find(self, code: str) -> DefaultCertificationCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultCertificationCheckpoint) -> None:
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

    def list(self) -> list[DefaultCertificationCheckpoint]:
        out: list[DefaultCertificationCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_certification_checkpoint_store() -> DefaultCertificationCheckpointStore:
    return MemoryDefaultCertificationCheckpointStore(items={}, order=[])


@dataclass
class CachedDefaultCertificationCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultCertificationCheckpointStore
    entries: dict[str, DefaultCertificationCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultCertificationCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultCertificationCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultCertificationCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultCertificationCheckpoint]:
        return self.inner.list()


def new_cached_default_certification_checkpoint_store(
    inner: MemoryDefaultCertificationCheckpointStore,
    ttl: int,
    clock: Clock,
) -> DefaultCertificationCheckpointStore:
    return CachedDefaultCertificationCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultCertificationCheckpointQuery:
    """Selects default certification checkpoints. Empty fields match all."""

    region: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultCertificationCheckpoint) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultCertificationCheckpoint]) -> list[DefaultCertificationCheckpoint]:
        matched: list[DefaultCertificationCheckpoint] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_certification_checkpoints(
    store: DefaultCertificationCheckpointStore,
    query: DefaultCertificationCheckpointQuery,
) -> list[DefaultCertificationCheckpoint]:
    return query.apply(store.list())


@dataclass
class DefaultCertificationCheckpointView:
    """How screens and exports show a default certification checkpoint."""

    code_text: str
    label: str
    budget: str
    checksum_text: str
    ratio: str
    region: str
    margin: str
    status_label: str


def to_default_certification_checkpoint_view(
    item: DefaultCertificationCheckpoint,
) -> DefaultCertificationCheckpointView:
    return DefaultCertificationCheckpointView(
        code_text=truncate(item.code, 80),
        label=truncate(item.label, 64),
        budget=format(item.budget, ".2f"),
        checksum_text=truncate(item.checksum, 120),
        ratio=format(item.ratio, ".2f"),
        region=item.region,
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_certification_checkpoint_views(
    items: list[DefaultCertificationCheckpoint],
) -> list[DefaultCertificationCheckpointView]:
    views: list[DefaultCertificationCheckpointView] = []
    for item in items:
        views.append(to_default_certification_checkpoint_view(item))
    return views


def sum_default_certification_checkpoint_view(view: DefaultCertificationCheckpointView) -> float:
    parsed_budget = float(view.budget)
    parsed_ratio = float(view.ratio)
    parsed_margin = float(view.margin)
    return parsed_budget + parsed_ratio + parsed_margin


@dataclass
class DefaultCertificationCheckpointDesk:
    """Moves default certification checkpoints through their life cycle and keeps a journal of what it did."""

    store: DefaultCertificationCheckpointStore
    validator: DefaultCertificationCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default certification checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultCertificationCheckpointStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default certification checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultCertificationCheckpointStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_default_certification_checkpoint_desk(
    store: DefaultCertificationCheckpointStore,
    clock: Clock,
) -> DefaultCertificationCheckpointDesk:
    return DefaultCertificationCheckpointDesk(
        store=store,
        validator=default_default_certification_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def default_certification_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def default_certification_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_default_certification_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_default_certification_checkpoint(score: float) -> str:
    """Names the band a default certification checkpoint score falls in."""
    if score < 90.6:
        return "ok"
    if score < 96.4:
        return "watch"
    return "high"
