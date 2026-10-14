"""Global domain mappings: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class GlobalDomainMappingStatus(StrEnum):
    """Where a global domain mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalDomainMapping:
    """One global domain mapping, with what the planners need to act on it."""

    code: str
    title: str
    checksum: str
    job_id: str
    expires_at: int
    reviewer: str
    description: str
    label: str
    discount: float
    null_ratio: float
    threshold: float
    status: GlobalDomainMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalDomainMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalDomainMappingStatus) -> bool:
        match self.status:
            case GlobalDomainMappingStatus.IDLE:
                match next_:
                    case GlobalDomainMappingStatus.STOPPED:
                        return True
                return False
            case GlobalDomainMappingStatus.WARMING:
                return next_ == GlobalDomainMappingStatus.READY or next_ == GlobalDomainMappingStatus.STOPPED
            case GlobalDomainMappingStatus.READY:
                match next_:
                    case GlobalDomainMappingStatus.STOPPED:
                        return True
                return False
            case GlobalDomainMappingStatus.DRAINING:
                match next_:
                    case GlobalDomainMappingStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalDomainMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global domain mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'global domain mapping'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.expires_at) * self.threshold, 2)

    def copy(self) -> GlobalDomainMapping:
        return GlobalDomainMapping(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            job_id=self.job_id,
            expires_at=self.expires_at,
            reviewer=self.reviewer,
            description=self.description,
            label=self.label,
            discount=self.discount,
            null_ratio=self.null_ratio,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_domain_mapping(code: str, title: str) -> GlobalDomainMapping:
    """Starts a global domain mapping in status idle."""
    return GlobalDomainMapping(
        code=code,
        title=title,
        checksum="",
        job_id="",
        expires_at=0,
        reviewer="",
        description="",
        label="",
        discount=0.0,
        null_ratio=0.0,
        threshold=0.0,
        status=GlobalDomainMappingStatus.IDLE,
    )


class GlobalDomainMappingRule(Protocol):
    """A rule a global domain mapping must pass. Check returns its problems, or none."""

    def check(self, item: GlobalDomainMapping) -> list[str]: ...


@dataclass
class GlobalDomainMappingCodePrefixRule:
    prefix: str

    def check(self, item: GlobalDomainMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalDomainMappingRequiredCodeRule:
    message: str

    def check(self, item: GlobalDomainMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDomainMappingChecksumLengthRule:
    max_length: int

    def check(self, item: GlobalDomainMapping) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDomainMappingJobIdLengthRule:
    max_length: int

    def check(self, item: GlobalDomainMapping) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDomainMappingTitleLengthRule:
    max_length: int

    def check(self, item: GlobalDomainMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDomainMappingValidator:
    """Runs every rule of a global domain mapping."""

    rules: list[GlobalDomainMappingRule]

    def validate(self, item: GlobalDomainMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalDomainMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalDomainMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_domain_mapping_validator() -> GlobalDomainMappingValidator:
    return GlobalDomainMappingValidator(
        rules=[GlobalDomainMappingCodePrefixRule(prefix="REF"), GlobalDomainMappingRequiredCodeRule(message="global domain mapping needs a value"), GlobalDomainMappingChecksumLengthRule(max_length=16), GlobalDomainMappingJobIdLengthRule(max_length=32), GlobalDomainMappingTitleLengthRule(max_length=32)],
    )


class GlobalDomainMappingStore(Protocol):
    """Keeps global domain mappings by code."""

    def find(self, code: str) -> GlobalDomainMapping | None: ...

    def save(self, item: GlobalDomainMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalDomainMapping]: ...


@dataclass
class MemoryGlobalDomainMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalDomainMapping]
    order: list[str]

    def find(self, code: str) -> GlobalDomainMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalDomainMapping) -> None:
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

    def list(self) -> list[GlobalDomainMapping]:
        out: list[GlobalDomainMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_domain_mapping_store() -> GlobalDomainMappingStore:
    return MemoryGlobalDomainMappingStore(items={}, order=[])


@dataclass
class CachedGlobalDomainMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalDomainMappingStore
    entries: dict[str, GlobalDomainMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalDomainMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalDomainMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalDomainMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalDomainMapping]:
        return self.inner.list()


def new_cached_global_domain_mapping_store(
    inner: MemoryGlobalDomainMappingStore,
    ttl: int,
    clock: Clock,
) -> GlobalDomainMappingStore:
    return CachedGlobalDomainMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalDomainMappingQuery:
    """Selects global domain mappings. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalDomainMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalDomainMapping]) -> list[GlobalDomainMapping]:
        matched: list[GlobalDomainMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_domain_mappings(
    store: GlobalDomainMappingStore,
    query: GlobalDomainMappingQuery,
) -> list[GlobalDomainMapping]:
    return query.apply(store.list())


@dataclass
class GlobalDomainMappingView:
    """How screens and exports show a global domain mapping."""

    code: str
    title: str
    checksum: str
    job_id: str
    expires_at: str
    reviewer_text: str
    description: str
    label: str
    discount_text: str
    null_ratio: str
    threshold_text: str
    status_label: str


def to_global_domain_mapping_view(item: GlobalDomainMapping) -> GlobalDomainMappingView:
    return GlobalDomainMappingView(
        code=item.code,
        title=item.title,
        checksum=item.checksum,
        job_id=truncate(item.job_id, 40),
        expires_at=str(item.expires_at),
        reviewer_text=item.reviewer,
        description=truncate(item.description, 40),
        label=truncate(item.label, 80),
        discount_text=format(item.discount, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_domain_mapping_views(items: list[GlobalDomainMapping]) -> list[GlobalDomainMappingView]:
    views: list[GlobalDomainMappingView] = []
    for item in items:
        views.append(to_global_domain_mapping_view(item))
    return views


def sum_global_domain_mapping_view(view: GlobalDomainMappingView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_discount = float(view.discount_text)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_expires_at) + parsed_discount + parsed_null_ratio


@dataclass
class GlobalDomainMappingService:
    """Moves global domain mappings through their life cycle and keeps a journal of what it did."""

    store: GlobalDomainMappingStore
    validator: GlobalDomainMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global domain mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalDomainMappingStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global domain mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalDomainMappingStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_global_domain_mapping_service(store: GlobalDomainMappingStore, clock: Clock) -> GlobalDomainMappingService:
    return GlobalDomainMappingService(
        store=store,
        validator=default_global_domain_mapping_validator(),
        clock=clock,
        journal=[],
    )


def global_domain_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51242.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51242.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_global_domain_mapping(score: float) -> str:
    """Names the band a global domain mapping score falls in."""
    if score < 38.7:
        return "high"
    if score < 77.9:
        return "medium"
    return "ok"


def normalize_global_domain_mapping_code(code: str) -> str:
    """Puts a global domain mapping code in its canonical GDM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GDM-"):
        return clean
    return f"GDM-{clean.replace(' ', '-')}"


def global_domain_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
