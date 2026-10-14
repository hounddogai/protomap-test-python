"""Seasonal variant batches: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SeasonalVariantBatchStatus(StrEnum):
    """Where a seasonal variant batch is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SeasonalVariantBatch:
    """A seasonal variant batch. Its code is unique within a tenant."""

    code: str
    name: str
    rate: float
    freshness_hours: int
    archived: bool
    locale: str
    partition: str
    attributes: dict[str, str]
    maximum: float
    owner_team: str
    status: SeasonalVariantBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalVariantBatchStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SeasonalVariantBatchStatus) -> bool:
        match self.status:
            case SeasonalVariantBatchStatus.PLANNED:
                match next_:
                    case SeasonalVariantBatchStatus.SCHEDULED | SeasonalVariantBatchStatus.CANCELLED:
                        return True
                return False
            case SeasonalVariantBatchStatus.SCHEDULED:
                match next_:
                    case SeasonalVariantBatchStatus.CANCELLED:
                        return True
                return False
            case SeasonalVariantBatchStatus.IN_PROGRESS:
                match next_:
                    case SeasonalVariantBatchStatus.CANCELLED:
                        return True
                return False
            case SeasonalVariantBatchStatus.COMPLETED:
                return next_ == SeasonalVariantBatchStatus.CANCELLED
        return False

    def move_to(self, next_: SeasonalVariantBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal variant batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal variant batch'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_volume(self) -> float:
        return round(float(self.freshness_hours) + self.maximum, 2)

    def copy(self) -> SeasonalVariantBatch:
        return SeasonalVariantBatch(
            code=self.code,
            name=self.name,
            rate=self.rate,
            freshness_hours=self.freshness_hours,
            archived=self.archived,
            locale=self.locale,
            partition=self.partition,
            attributes=self.attributes,
            maximum=self.maximum,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_seasonal_variant_batch(code: str, name: str) -> SeasonalVariantBatch:
    """Starts a seasonal variant batch in status planned."""
    return SeasonalVariantBatch(
        code=code,
        name=name,
        rate=0.0,
        freshness_hours=0,
        archived=False,
        locale="",
        partition="",
        attributes={},
        maximum=0.0,
        owner_team="",
        status=SeasonalVariantBatchStatus.PLANNED,
    )


class SeasonalVariantBatchRule(Protocol):
    """A rule a seasonal variant batch must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalVariantBatch) -> list[str]: ...


@dataclass
class SeasonalVariantBatchCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalVariantBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalVariantBatchRequiredLocaleRule:
    message: str

    def check(self, item: SeasonalVariantBatch) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalVariantBatchPartitionLengthRule:
    max_length: int

    def check(self, item: SeasonalVariantBatch) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalVariantBatchArchivedGuardRule:
    limit: float

    def check(self, item: SeasonalVariantBatch) -> list[str]:
        if item.archived and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while archived"]
        return []


@dataclass
class SeasonalVariantBatchLocaleLengthRule:
    max_length: int

    def check(self, item: SeasonalVariantBatch) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalVariantBatchRequiredNameRule:
    message: str

    def check(self, item: SeasonalVariantBatch) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalVariantBatchValidator:
    """Runs every rule of a seasonal variant batch."""

    rules: list[SeasonalVariantBatchRule]

    def validate(self, item: SeasonalVariantBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalVariantBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalVariantBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_variant_batch_validator() -> SeasonalVariantBatchValidator:
    return SeasonalVariantBatchValidator(
        rules=[SeasonalVariantBatchCodePrefixRule(prefix="Q"), SeasonalVariantBatchRequiredLocaleRule(message="seasonal variant batch needs this field"), SeasonalVariantBatchPartitionLengthRule(max_length=86400), SeasonalVariantBatchArchivedGuardRule(limit=7.1), SeasonalVariantBatchLocaleLengthRule(max_length=86400), SeasonalVariantBatchRequiredNameRule(message="seasonal variant batch needs a value")],
    )


class SeasonalVariantBatchStore(Protocol):
    """Keeps seasonal variant batches by code."""

    def find(self, code: str) -> SeasonalVariantBatch | None: ...

    def save(self, item: SeasonalVariantBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalVariantBatch]: ...


@dataclass
class MemorySeasonalVariantBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalVariantBatch]
    order: list[str]

    def find(self, code: str) -> SeasonalVariantBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalVariantBatch) -> None:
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

    def list(self) -> list[SeasonalVariantBatch]:
        out: list[SeasonalVariantBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_variant_batch_store() -> SeasonalVariantBatchStore:
    return MemorySeasonalVariantBatchStore(items={}, order=[])


@dataclass
class CachedSeasonalVariantBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalVariantBatchStore
    entries: dict[str, SeasonalVariantBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalVariantBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalVariantBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalVariantBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalVariantBatch]:
        return self.inner.list()


def new_cached_seasonal_variant_batch_store(
    inner: MemorySeasonalVariantBatchStore,
    ttl: int,
    clock: Clock,
) -> SeasonalVariantBatchStore:
    return CachedSeasonalVariantBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalVariantBatchQuery:
    """Selects seasonal variant batches. Empty fields match all."""

    locale: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalVariantBatch) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalVariantBatch]) -> list[SeasonalVariantBatch]:
        matched: list[SeasonalVariantBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_variant_batches(
    store: SeasonalVariantBatchStore,
    query: SeasonalVariantBatchQuery,
) -> list[SeasonalVariantBatch]:
    return query.apply(store.list())


@dataclass
class SeasonalVariantBatchView:
    """How screens and exports show a seasonal variant batch."""

    code: str
    name_text: str
    rate: str
    freshness_hours_text: str
    archived: str
    locale: str
    partition: str
    maximum: str
    owner_team_text: str
    status_label: str


def to_seasonal_variant_batch_view(item: SeasonalVariantBatch) -> SeasonalVariantBatchView:
    return SeasonalVariantBatchView(
        code=truncate(item.code, 64),
        name_text=item.name,
        rate=format(item.rate, ".2f"),
        freshness_hours_text=str(item.freshness_hours),
        archived=f"{item.archived}",
        locale=item.locale,
        partition=item.partition,
        maximum=format(item.maximum, ".2f"),
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_variant_batch_views(items: list[SeasonalVariantBatch]) -> list[SeasonalVariantBatchView]:
    views: list[SeasonalVariantBatchView] = []
    for item in items:
        views.append(to_seasonal_variant_batch_view(item))
    return views


def sum_seasonal_variant_batch_view(view: SeasonalVariantBatchView) -> float:
    parsed_rate = float(view.rate)
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_maximum = float(view.maximum)
    return parsed_rate + float(parsed_freshness_hours) + parsed_maximum


@dataclass
class SeasonalVariantBatchService:
    """Moves seasonal variant batches through their life cycle and keeps a journal of what it did."""

    store: SeasonalVariantBatchStore
    validator: SeasonalVariantBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal variant batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalVariantBatchStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal variant batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalVariantBatchStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_seasonal_variant_batch_service(
    store: SeasonalVariantBatchStore,
    clock: Clock,
) -> SeasonalVariantBatchService:
    return SeasonalVariantBatchService(
        store=store,
        validator=default_seasonal_variant_batch_validator(),
        clock=clock,
        journal=[],
    )


def seasonal_variant_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_seasonal_variant_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-variant-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_seasonal_variant_batch_code(code: str) -> str:
    """Puts a seasonal variant batch code in its canonical SVB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SVB-"):
        return clean
    return f"SVB-{clean.replace(' ', '-')}"
