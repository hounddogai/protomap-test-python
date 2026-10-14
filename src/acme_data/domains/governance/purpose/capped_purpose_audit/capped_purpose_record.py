"""Capped purpose records: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class CappedPurposeRecordStatus(StrEnum):
    """Where a capped purpose record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedPurposeRecord:
    """A capped purpose record. Its code is unique within a tenant."""

    code: str
    name: str
    archived: bool
    label: str
    job_id: str
    freshness_hours: int
    owner_team: str
    rate: float
    status: CappedPurposeRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedPurposeRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedPurposeRecordStatus) -> bool:
        match self.status:
            case CappedPurposeRecordStatus.DRAFT:
                match next_:
                    case CappedPurposeRecordStatus.SUSPENDED:
                        return True
                return False
            case CappedPurposeRecordStatus.PENDING:
                match next_:
                    case CappedPurposeRecordStatus.ACTIVE:
                        return True
                return False
            case CappedPurposeRecordStatus.ACTIVE:
                match next_:
                    case CappedPurposeRecordStatus.SUSPENDED:
                        return True
                return False
            case CappedPurposeRecordStatus.SUSPENDED:
                return next_ == CappedPurposeRecordStatus.CLOSED
        return False

    def move_to(self, next_: CappedPurposeRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped purpose record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped purpose record'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.freshness_hours) - self.rate, 2)

    def copy(self) -> CappedPurposeRecord:
        return CappedPurposeRecord(
            code=self.code,
            name=self.name,
            archived=self.archived,
            label=self.label,
            job_id=self.job_id,
            freshness_hours=self.freshness_hours,
            owner_team=self.owner_team,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_capped_purpose_record(code: str, name: str) -> CappedPurposeRecord:
    """Starts a capped purpose record in status draft."""
    return CappedPurposeRecord(
        code=code,
        name=name,
        archived=False,
        label="",
        job_id="",
        freshness_hours=0,
        owner_team="",
        rate=0.0,
        status=CappedPurposeRecordStatus.DRAFT,
    )


class CappedPurposeRecordRule(Protocol):
    """A rule a capped purpose record must pass. Check returns its problems, or none."""

    def check(self, item: CappedPurposeRecord) -> list[str]: ...


@dataclass
class CappedPurposeRecordRequiredNameRule:
    message: str

    def check(self, item: CappedPurposeRecord) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedPurposeRecordNameLengthRule:
    max_length: int

    def check(self, item: CappedPurposeRecord) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedPurposeRecordRequiredLabelRule:
    message: str

    def check(self, item: CappedPurposeRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedPurposeRecordCodePrefixRule:
    prefix: str

    def check(self, item: CappedPurposeRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedPurposeRecordCodeLengthRule:
    max_length: int

    def check(self, item: CappedPurposeRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedPurposeRecordRateRangeRule:
    min: float
    max: float

    def check(self, item: CappedPurposeRecord) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedPurposeRecordValidator:
    """Runs every rule of a capped purpose record."""

    rules: list[CappedPurposeRecordRule]

    def validate(self, item: CappedPurposeRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedPurposeRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedPurposeRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_purpose_record_validator() -> CappedPurposeRecordValidator:
    return CappedPurposeRecordValidator(
        rules=[CappedPurposeRecordRequiredNameRule(message="capped purpose record needs an entry"), CappedPurposeRecordNameLengthRule(max_length=64), CappedPurposeRecordRequiredLabelRule(message="capped purpose record needs a value"), CappedPurposeRecordCodePrefixRule(prefix="REF"), CappedPurposeRecordCodeLengthRule(max_length=32), CappedPurposeRecordRateRangeRule(min=8.4, max=4527.4)],
    )


class CappedPurposeRecordStore(Protocol):
    """Keeps capped purpose records by code."""

    def find(self, code: str) -> CappedPurposeRecord | None: ...

    def save(self, item: CappedPurposeRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedPurposeRecord]: ...


@dataclass
class MemoryCappedPurposeRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedPurposeRecord]
    order: list[str]

    def find(self, code: str) -> CappedPurposeRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedPurposeRecord) -> None:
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

    def list(self) -> list[CappedPurposeRecord]:
        out: list[CappedPurposeRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_purpose_record_store() -> CappedPurposeRecordStore:
    return MemoryCappedPurposeRecordStore(items={}, order=[])


@dataclass
class CachedCappedPurposeRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedPurposeRecordStore
    entries: dict[str, CappedPurposeRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedPurposeRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedPurposeRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedPurposeRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedPurposeRecord]:
        return self.inner.list()


def new_cached_capped_purpose_record_store(
    inner: MemoryCappedPurposeRecordStore,
    ttl: int,
    clock: Clock,
) -> CappedPurposeRecordStore:
    return CachedCappedPurposeRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedPurposeRecordQuery:
    """Selects capped purpose records. Empty fields match all."""

    owner_team: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedPurposeRecord) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedPurposeRecord]) -> list[CappedPurposeRecord]:
        matched: list[CappedPurposeRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_purpose_records(
    store: CappedPurposeRecordStore,
    query: CappedPurposeRecordQuery,
) -> list[CappedPurposeRecord]:
    return query.apply(store.list())


@dataclass
class CappedPurposeRecordView:
    """How screens and exports show a capped purpose record."""

    code: str
    name_text: str
    archived: str
    label: str
    job_id: str
    freshness_hours: str
    owner_team: str
    rate: str
    status_label: str


def to_capped_purpose_record_view(item: CappedPurposeRecord) -> CappedPurposeRecordView:
    return CappedPurposeRecordView(
        code=item.code,
        name_text=item.name,
        archived=f"{item.archived}",
        label=item.label,
        job_id=item.job_id,
        freshness_hours=str(item.freshness_hours),
        owner_team=truncate(item.owner_team, 80),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_purpose_record_views(items: list[CappedPurposeRecord]) -> list[CappedPurposeRecordView]:
    views: list[CappedPurposeRecordView] = []
    for item in items:
        views.append(to_capped_purpose_record_view(item))
    return views


def sum_capped_purpose_record_view(view: CappedPurposeRecordView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_rate = float(view.rate)
    return float(parsed_freshness_hours) + parsed_rate


@dataclass
class CappedPurposeRecordCoordinator:
    """Moves capped purpose records through their life cycle and keeps a journal of what it did."""

    store: CappedPurposeRecordStore
    validator: CappedPurposeRecordValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped purpose record {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedPurposeRecordStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped purpose record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedPurposeRecordStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_capped_purpose_record_coordinator(
    store: CappedPurposeRecordStore,
    clock: Clock,
) -> CappedPurposeRecordCoordinator:
    return CappedPurposeRecordCoordinator(
        store=store,
        validator=default_capped_purpose_record_validator(),
        clock=clock,
        journal=[],
    )


def normalize_capped_purpose_record_code(code: str) -> str:
    """Puts a capped purpose record code in its canonical CPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CPR-"):
        return clean
    return f"CPR-{clean.replace(' ', '-')}"


def capped_purpose_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
