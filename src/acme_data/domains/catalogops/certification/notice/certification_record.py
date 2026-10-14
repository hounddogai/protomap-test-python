"""Certification records: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CertificationRecordStatus(StrEnum):
    """Where a certification record is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CertificationRecord:
    """A certification record as the certification team keeps it."""

    code: str
    label: str
    revision: int
    owner_id: str
    owner_team: str
    channel: str
    floor_value: float
    null_ratio: float
    status: CertificationRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationRecordStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CertificationRecordStatus) -> bool:
        match self.status:
            case CertificationRecordStatus.PROPOSED:
                return next_ == CertificationRecordStatus.REJECTED
            case CertificationRecordStatus.APPROVED:
                return next_ == CertificationRecordStatus.REJECTED or next_ == CertificationRecordStatus.WITHDRAWN
            case CertificationRecordStatus.REJECTED:
                match next_:
                    case CertificationRecordStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'certification record'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.null_ratio - float(self.revision), 2)

    def copy(self) -> CertificationRecord:
        return CertificationRecord(
            code=self.code,
            label=self.label,
            revision=self.revision,
            owner_id=self.owner_id,
            owner_team=self.owner_team,
            channel=self.channel,
            floor_value=self.floor_value,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_certification_record(code: str, label: str) -> CertificationRecord:
    """Starts a certification record in status proposed."""
    return CertificationRecord(
        code=code,
        label=label,
        revision=0,
        owner_id="",
        owner_team="",
        channel="",
        floor_value=0.0,
        null_ratio=0.0,
        status=CertificationRecordStatus.PROPOSED,
    )


class CertificationRecordRule(Protocol):
    """A rule a certification record must pass. Check returns its problems, or none."""

    def check(self, item: CertificationRecord) -> list[str]: ...


@dataclass
class CertificationRecordRevisionRangeRule:
    min: int
    max: int

    def check(self, item: CertificationRecord) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationRecordFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: CertificationRecord) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationRecordNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: CertificationRecord) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationRecordRequiredOwnerTeamRule:
    message: str

    def check(self, item: CertificationRecord) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationRecordOwnerTeamLengthRule:
    max_length: int

    def check(self, item: CertificationRecord) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationRecordValidator:
    """Runs every rule of a certification record."""

    rules: list[CertificationRecordRule]

    def validate(self, item: CertificationRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_record_validator() -> CertificationRecordValidator:
    return CertificationRecordValidator(
        rules=[CertificationRecordRevisionRangeRule(min=64, max=3600), CertificationRecordFloorValueRangeRule(min=5.6, max=4115.9), CertificationRecordNullRatioRangeRule(min=1.9, max=403.5), CertificationRecordRequiredOwnerTeamRule(message="certification record needs a value"), CertificationRecordOwnerTeamLengthRule(max_length=1000)],
    )


class CertificationRecordStore(Protocol):
    """Keeps certification records by code."""

    def find(self, code: str) -> CertificationRecord | None: ...

    def save(self, item: CertificationRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationRecord]: ...


@dataclass
class MemoryCertificationRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationRecord]
    order: list[str]

    def find(self, code: str) -> CertificationRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationRecord) -> None:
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

    def list(self) -> list[CertificationRecord]:
        out: list[CertificationRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_record_store() -> CertificationRecordStore:
    return MemoryCertificationRecordStore(items={}, order=[])


@dataclass
class CachedCertificationRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationRecordStore
    entries: dict[str, CertificationRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationRecord]:
        return self.inner.list()


def new_cached_certification_record_store(
    inner: MemoryCertificationRecordStore,
    ttl: int,
    clock: Clock,
) -> CertificationRecordStore:
    return CachedCertificationRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationRecordQuery:
    """Selects certification records. Empty fields match all."""

    owner_team: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationRecord) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationRecord]) -> list[CertificationRecord]:
        matched: list[CertificationRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_records(
    store: CertificationRecordStore,
    query: CertificationRecordQuery,
) -> list[CertificationRecord]:
    return query.apply(store.list())


@dataclass
class CertificationRecordDesk:
    """Moves certification records through their life cycle and keeps a journal of what it did."""

    store: CertificationRecordStore
    validator: CertificationRecordValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification record {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationRecordStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationRecordStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_certification_record_desk(store: CertificationRecordStore, clock: Clock) -> CertificationRecordDesk:
    return CertificationRecordDesk(
        store=store,
        validator=default_certification_record_validator(),
        clock=clock,
        journal=[],
    )


def certification_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def certification_record_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_certification_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
