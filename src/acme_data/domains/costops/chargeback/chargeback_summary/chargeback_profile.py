"""Chargeback profiles: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class ChargebackProfileStatus(StrEnum):
    """Where a chargeback profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ChargebackProfile:
    """One chargeback profile, with what the planners need to act on it."""

    code: str
    name: str
    external_ref: str
    limit: int
    watermark: int
    revision: int
    floor_value: float
    priority: int
    phone: str
    bytes_scanned: int
    country: str
    status: ChargebackProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ChargebackProfileStatus) -> bool:
        match self.status:
            case ChargebackProfileStatus.PROPOSED:
                match next_:
                    case ChargebackProfileStatus.WITHDRAWN:
                        return True
                return False
            case ChargebackProfileStatus.APPROVED:
                match next_:
                    case ChargebackProfileStatus.WITHDRAWN:
                        return True
                return False
            case ChargebackProfileStatus.REJECTED:
                match next_:
                    case ChargebackProfileStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ChargebackProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_exposure(self) -> float:
        return round(float(self.priority) + float(self.watermark), 2)

    def copy(self) -> ChargebackProfile:
        return ChargebackProfile(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            limit=self.limit,
            watermark=self.watermark,
            revision=self.revision,
            floor_value=self.floor_value,
            priority=self.priority,
            phone=self.phone,
            bytes_scanned=self.bytes_scanned,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_chargeback_profile(code: str, name: str) -> ChargebackProfile:
    """Starts a chargeback profile in status proposed."""
    return ChargebackProfile(
        code=code,
        name=name,
        external_ref="",
        limit=0,
        watermark=0,
        revision=0,
        floor_value=0.0,
        priority=0,
        phone="",
        bytes_scanned=0,
        country="",
        status=ChargebackProfileStatus.PROPOSED,
    )


class ChargebackProfileRule(Protocol):
    """A rule a chargeback profile must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackProfile) -> list[str]: ...


@dataclass
class ChargebackProfileCodePrefixRule:
    prefix: str

    def check(self, item: ChargebackProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ChargebackProfileNameLengthRule:
    max_length: int

    def check(self, item: ChargebackProfile) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackProfileRequiredCodeRule:
    message: str

    def check(self, item: ChargebackProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackProfileAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ChargebackProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class ChargebackProfileRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ChargebackProfile) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ChargebackProfileValidator:
    """Runs every rule of a chargeback profile."""

    rules: list[ChargebackProfileRule]

    def validate(self, item: ChargebackProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_profile_validator() -> ChargebackProfileValidator:
    return ChargebackProfileValidator(
        rules=[ChargebackProfileCodePrefixRule(prefix="OPS"), ChargebackProfileNameLengthRule(max_length=1000), ChargebackProfileRequiredCodeRule(message="chargeback profile needs this field"), ChargebackProfileAllowedCodeRule(allowed=[]), ChargebackProfileRevisionRangeRule(min=32, max=1000)],
    )


class ChargebackProfileStore(Protocol):
    """Keeps chargeback profiles by code."""

    def find(self, code: str) -> ChargebackProfile | None: ...

    def save(self, item: ChargebackProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackProfile]: ...


@dataclass
class MemoryChargebackProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackProfile]
    order: list[str]

    def find(self, code: str) -> ChargebackProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackProfile) -> None:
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

    def list(self) -> list[ChargebackProfile]:
        out: list[ChargebackProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_profile_store() -> ChargebackProfileStore:
    return MemoryChargebackProfileStore(items={}, order=[])


@dataclass
class CachedChargebackProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackProfileStore
    entries: dict[str, ChargebackProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackProfile]:
        return self.inner.list()


def new_cached_chargeback_profile_store(
    inner: MemoryChargebackProfileStore,
    ttl: int,
    clock: Clock,
) -> ChargebackProfileStore:
    return CachedChargebackProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ChargebackProfileQuery:
    """Selects chargeback profiles. Empty fields match all."""

    country: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackProfile) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackProfile]) -> list[ChargebackProfile]:
        matched: list[ChargebackProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_profiles(
    store: ChargebackProfileStore,
    query: ChargebackProfileQuery,
) -> list[ChargebackProfile]:
    return query.apply(store.list())


@dataclass
class ChargebackProfileCoordinator:
    """Moves chargeback profiles through their life cycle and keeps a journal of what it did."""

    store: ChargebackProfileStore
    validator: ChargebackProfileValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(ChargebackProfileStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ChargebackProfileStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_chargeback_profile_coordinator(store: ChargebackProfileStore, clock: Clock) -> ChargebackProfileCoordinator:
    return ChargebackProfileCoordinator(
        store=store,
        validator=default_chargeback_profile_validator(),
        clock=clock,
        journal=[],
    )


def chargeback_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def normalize_chargeback_profile_code(code: str) -> str:
    """Puts a chargeback profile code in its canonical CP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CP-"):
        return clean
    return f"CP-{clean.replace(' ', '-')}"
