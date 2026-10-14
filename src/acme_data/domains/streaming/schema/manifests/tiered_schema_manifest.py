"""Tiered schema manifests: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class TieredSchemaManifestStatus(StrEnum):
    """Where a tiered schema manifest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredSchemaManifest:
    """One tiered schema manifest, with what the planners need to act on it."""

    code: str
    title: str
    model_id: str
    active: bool
    locale: str
    external_ref: str
    region: str
    quantity: int
    status: TieredSchemaManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredSchemaManifestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredSchemaManifestStatus) -> bool:
        match self.status:
            case TieredSchemaManifestStatus.IDLE:
                match next_:
                    case TieredSchemaManifestStatus.WARMING | TieredSchemaManifestStatus.DRAINING:
                        return True
                return False
            case TieredSchemaManifestStatus.WARMING:
                return next_ == TieredSchemaManifestStatus.READY or next_ == TieredSchemaManifestStatus.STOPPED
            case TieredSchemaManifestStatus.READY:
                match next_:
                    case TieredSchemaManifestStatus.STOPPED:
                        return True
                return False
            case TieredSchemaManifestStatus.DRAINING:
                return next_ == TieredSchemaManifestStatus.STOPPED
        return False

    def move_to(self, next_: TieredSchemaManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered schema manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> TieredSchemaManifest:
        return TieredSchemaManifest(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            active=self.active,
            locale=self.locale,
            external_ref=self.external_ref,
            region=self.region,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_tiered_schema_manifest(code: str, title: str) -> TieredSchemaManifest:
    """Starts a tiered schema manifest in status idle."""
    return TieredSchemaManifest(
        code=code,
        title=title,
        model_id="",
        active=False,
        locale="",
        external_ref="",
        region="",
        quantity=0,
        status=TieredSchemaManifestStatus.IDLE,
    )


class TieredSchemaManifestRule(Protocol):
    """A rule a tiered schema manifest must pass. Check returns its problems, or none."""

    def check(self, item: TieredSchemaManifest) -> list[str]: ...


@dataclass
class TieredSchemaManifestRequiredCodeRule:
    message: str

    def check(self, item: TieredSchemaManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredSchemaManifestTitleLengthRule:
    max_length: int

    def check(self, item: TieredSchemaManifest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSchemaManifestRequiredModelIdRule:
    message: str

    def check(self, item: TieredSchemaManifest) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredSchemaManifestRequiredTitleRule:
    message: str

    def check(self, item: TieredSchemaManifest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredSchemaManifestCodePrefixRule:
    prefix: str

    def check(self, item: TieredSchemaManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredSchemaManifestValidator:
    """Runs every rule of a tiered schema manifest."""

    rules: list[TieredSchemaManifestRule]

    def validate(self, item: TieredSchemaManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredSchemaManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredSchemaManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_schema_manifest_validator() -> TieredSchemaManifestValidator:
    return TieredSchemaManifestValidator(
        rules=[TieredSchemaManifestRequiredCodeRule(message="tiered schema manifest needs this field"), TieredSchemaManifestTitleLengthRule(max_length=1000), TieredSchemaManifestRequiredModelIdRule(message="tiered schema manifest needs a value"), TieredSchemaManifestRequiredTitleRule(message="tiered schema manifest needs this field"), TieredSchemaManifestCodePrefixRule(prefix="ACM")],
    )


class TieredSchemaManifestStore(Protocol):
    """Keeps tiered schema manifests by code."""

    def find(self, code: str) -> TieredSchemaManifest | None: ...

    def save(self, item: TieredSchemaManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredSchemaManifest]: ...


@dataclass
class MemoryTieredSchemaManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredSchemaManifest]
    order: list[str]

    def find(self, code: str) -> TieredSchemaManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredSchemaManifest) -> None:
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

    def list(self) -> list[TieredSchemaManifest]:
        out: list[TieredSchemaManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_schema_manifest_store() -> TieredSchemaManifestStore:
    return MemoryTieredSchemaManifestStore(items={}, order=[])


@dataclass
class CachedTieredSchemaManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredSchemaManifestStore
    entries: dict[str, TieredSchemaManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredSchemaManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredSchemaManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredSchemaManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredSchemaManifest]:
        return self.inner.list()


def new_cached_tiered_schema_manifest_store(
    inner: MemoryTieredSchemaManifestStore,
    ttl: int,
    clock: Clock,
) -> TieredSchemaManifestStore:
    return CachedTieredSchemaManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredSchemaManifestQuery:
    """Selects tiered schema manifests. Empty fields match all."""

    locale: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredSchemaManifest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredSchemaManifest]) -> list[TieredSchemaManifest]:
        matched: list[TieredSchemaManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_schema_manifests(
    store: TieredSchemaManifestStore,
    query: TieredSchemaManifestQuery,
) -> list[TieredSchemaManifest]:
    return query.apply(store.list())


@dataclass
class TieredSchemaManifestDesk:
    """Moves tiered schema manifests through their life cycle and keeps a journal of what it did."""

    store: TieredSchemaManifestStore
    validator: TieredSchemaManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered schema manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredSchemaManifestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered schema manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredSchemaManifestStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_tiered_schema_manifest_desk(store: TieredSchemaManifestStore, clock: Clock) -> TieredSchemaManifestDesk:
    return TieredSchemaManifestDesk(
        store=store,
        validator=default_tiered_schema_manifest_validator(),
        clock=clock,
        journal=[],
    )


def tiered_schema_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_tiered_schema_manifest_code(code: str) -> str:
    """Puts a tiered schema manifest code in its canonical TSM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TSM-"):
        return clean
    return f"TSM-{clean.replace(' ', '-')}"


def tiered_schema_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
