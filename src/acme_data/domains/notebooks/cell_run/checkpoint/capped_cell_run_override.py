"""Capped cell run overrides: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CappedCellRunOverrideStatus(StrEnum):
    """Where a capped cell run override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedCellRunOverride:
    """A capped cell run override. Its code is unique within a tenant."""

    code: str
    label: str
    score: float
    quantity: int
    cost: float
    region: str
    attributes: dict[str, str]
    checksum: str
    column: str
    status: CappedCellRunOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCellRunOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedCellRunOverrideStatus) -> bool:
        match self.status:
            case CappedCellRunOverrideStatus.DRAFT:
                match next_:
                    case CappedCellRunOverrideStatus.ACTIVE | CappedCellRunOverrideStatus.SUSPENDED:
                        return True
                return False
            case CappedCellRunOverrideStatus.PENDING:
                return next_ == CappedCellRunOverrideStatus.SUSPENDED or next_ == CappedCellRunOverrideStatus.CLOSED
            case CappedCellRunOverrideStatus.ACTIVE:
                match next_:
                    case CappedCellRunOverrideStatus.SUSPENDED | CappedCellRunOverrideStatus.CLOSED:
                        return True
                return False
            case CappedCellRunOverrideStatus.SUSPENDED:
                return next_ == CappedCellRunOverrideStatus.CLOSED
        return False

    def move_to(self, next_: CappedCellRunOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped cell run override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_load(self) -> float:
        return round(self.cost + self.score, 2)

    def copy(self) -> CappedCellRunOverride:
        return CappedCellRunOverride(
            code=self.code,
            label=self.label,
            score=self.score,
            quantity=self.quantity,
            cost=self.cost,
            region=self.region,
            attributes=self.attributes,
            checksum=self.checksum,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_capped_cell_run_override(code: str, label: str) -> CappedCellRunOverride:
    """Starts a capped cell run override in status draft."""
    return CappedCellRunOverride(
        code=code,
        label=label,
        score=0.0,
        quantity=0,
        cost=0.0,
        region="",
        attributes={},
        checksum="",
        column="",
        status=CappedCellRunOverrideStatus.DRAFT,
    )


class CappedCellRunOverrideRule(Protocol):
    """A rule a capped cell run override must pass. Check returns its problems, or none."""

    def check(self, item: CappedCellRunOverride) -> list[str]: ...


@dataclass
class CappedCellRunOverrideScoreRangeRule:
    min: float
    max: float

    def check(self, item: CappedCellRunOverride) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class CappedCellRunOverrideRequiredCodeRule:
    message: str

    def check(self, item: CappedCellRunOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCellRunOverrideCodePrefixRule:
    prefix: str

    def check(self, item: CappedCellRunOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedCellRunOverrideChecksumLengthRule:
    max_length: int

    def check(self, item: CappedCellRunOverride) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCellRunOverrideValidator:
    """Runs every rule of a capped cell run override."""

    rules: list[CappedCellRunOverrideRule]

    def validate(self, item: CappedCellRunOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedCellRunOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCellRunOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_cell_run_override_validator() -> CappedCellRunOverrideValidator:
    return CappedCellRunOverrideValidator(
        rules=[CappedCellRunOverrideScoreRangeRule(min=6.8, max=669.1), CappedCellRunOverrideRequiredCodeRule(message="capped cell run override needs a value"), CappedCellRunOverrideCodePrefixRule(prefix="ACM"), CappedCellRunOverrideChecksumLengthRule(max_length=86400)],
    )


class CappedCellRunOverrideStore(Protocol):
    """Keeps capped cell run overrides by code."""

    def find(self, code: str) -> CappedCellRunOverride | None: ...

    def save(self, item: CappedCellRunOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedCellRunOverride]: ...


@dataclass
class MemoryCappedCellRunOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedCellRunOverride]
    order: list[str]

    def find(self, code: str) -> CappedCellRunOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedCellRunOverride) -> None:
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

    def list(self) -> list[CappedCellRunOverride]:
        out: list[CappedCellRunOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_cell_run_override_store() -> CappedCellRunOverrideStore:
    return MemoryCappedCellRunOverrideStore(items={}, order=[])


@dataclass
class CachedCappedCellRunOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedCellRunOverrideStore
    entries: dict[str, CappedCellRunOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedCellRunOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedCellRunOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedCellRunOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedCellRunOverride]:
        return self.inner.list()


def new_cached_capped_cell_run_override_store(
    inner: MemoryCappedCellRunOverrideStore,
    ttl: int,
    clock: Clock,
) -> CappedCellRunOverrideStore:
    return CachedCappedCellRunOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedCellRunOverrideQuery:
    """Selects capped cell run overrides. Empty fields match all."""

    region: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedCellRunOverride) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedCellRunOverride]) -> list[CappedCellRunOverride]:
        matched: list[CappedCellRunOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_cell_run_overrides(
    store: CappedCellRunOverrideStore,
    query: CappedCellRunOverrideQuery,
) -> list[CappedCellRunOverride]:
    return query.apply(store.list())


@dataclass
class CappedCellRunOverrideCoordinator:
    """Moves capped cell run overrides through their life cycle and keeps a journal of what it did."""

    store: CappedCellRunOverrideStore
    validator: CappedCellRunOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cell run override {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedCellRunOverrideStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cell run override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedCellRunOverrideStatus.CLOSED)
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


def new_capped_cell_run_override_coordinator(
    store: CappedCellRunOverrideStore,
    clock: Clock,
) -> CappedCellRunOverrideCoordinator:
    return CappedCellRunOverrideCoordinator(
        store=store,
        validator=default_capped_cell_run_override_validator(),
        clock=clock,
        journal=[],
    )


def normalize_capped_cell_run_override_code(code: str) -> str:
    """Puts a capped cell run override code in its canonical CCRO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CCRO-"):
        return clean
    return f"CCRO-{clean.replace(' ', '-')}"


def capped_cell_run_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def capped_cell_run_override_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
