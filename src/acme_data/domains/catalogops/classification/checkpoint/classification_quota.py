"""Classification quotas: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ClassificationQuotaStatus(StrEnum):
    """Where a classification quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ClassificationQuota:
    """The record of a classification quota and its current status."""

    code: str
    name: str
    created_at: int
    label: str
    owner_id: str
    checksum: str
    bytes_scanned: int
    contact_email: str
    job_id: str
    quantity: int
    status: ClassificationQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ClassificationQuotaStatus) -> bool:
        match self.status:
            case ClassificationQuotaStatus.REQUESTED:
                return next_ == ClassificationQuotaStatus.EXPIRED
            case ClassificationQuotaStatus.GRANTED:
                return next_ == ClassificationQuotaStatus.REVOKED or next_ == ClassificationQuotaStatus.EXPIRED
            case ClassificationQuotaStatus.REVOKED:
                match next_:
                    case ClassificationQuotaStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ClassificationQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_total(self) -> float:
        return round(float(self.bytes_scanned) + float(self.quantity), 2)

    def copy(self) -> ClassificationQuota:
        return ClassificationQuota(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            label=self.label,
            owner_id=self.owner_id,
            checksum=self.checksum,
            bytes_scanned=self.bytes_scanned,
            contact_email=self.contact_email,
            job_id=self.job_id,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_classification_quota(code: str, name: str) -> ClassificationQuota:
    """Starts a classification quota in status requested."""
    return ClassificationQuota(
        code=code,
        name=name,
        created_at=0,
        label="",
        owner_id="",
        checksum="",
        bytes_scanned=0,
        contact_email="",
        job_id="",
        quantity=0,
        status=ClassificationQuotaStatus.REQUESTED,
    )


class ClassificationQuotaRule(Protocol):
    """A rule a classification quota must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationQuota) -> list[str]: ...


@dataclass
class ClassificationQuotaQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationQuota) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class ClassificationQuotaRequiredOwnerIdRule:
    message: str

    def check(self, item: ClassificationQuota) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationQuotaCodeLengthRule:
    max_length: int

    def check(self, item: ClassificationQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationQuotaCodePrefixRule:
    prefix: str

    def check(self, item: ClassificationQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ClassificationQuotaRequiredCodeRule:
    message: str

    def check(self, item: ClassificationQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationQuotaCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationQuota) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ClassificationQuotaValidator:
    """Runs every rule of a classification quota."""

    rules: list[ClassificationQuotaRule]

    def validate(self, item: ClassificationQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ClassificationQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_quota_validator() -> ClassificationQuotaValidator:
    return ClassificationQuotaValidator(
        rules=[ClassificationQuotaQuantityRangeRule(min=32, max=1000), ClassificationQuotaRequiredOwnerIdRule(message="classification quota needs an entry"), ClassificationQuotaCodeLengthRule(max_length=3600), ClassificationQuotaCodePrefixRule(prefix="Q"), ClassificationQuotaRequiredCodeRule(message="classification quota needs an entry"), ClassificationQuotaCreatedAtRangeRule(min=120, max=86400)],
    )


class ClassificationQuotaStore(Protocol):
    """Keeps classification quotas by code."""

    def find(self, code: str) -> ClassificationQuota | None: ...

    def save(self, item: ClassificationQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationQuota]: ...


@dataclass
class MemoryClassificationQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationQuota]
    order: list[str]

    def find(self, code: str) -> ClassificationQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationQuota) -> None:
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

    def list(self) -> list[ClassificationQuota]:
        out: list[ClassificationQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_quota_store() -> ClassificationQuotaStore:
    return MemoryClassificationQuotaStore(items={}, order=[])


@dataclass
class CachedClassificationQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationQuotaStore
    entries: dict[str, ClassificationQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationQuota]:
        return self.inner.list()


def new_cached_classification_quota_store(
    inner: MemoryClassificationQuotaStore,
    ttl: int,
    clock: Clock,
) -> ClassificationQuotaStore:
    return CachedClassificationQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationQuotaQuery:
    """Selects classification quotas. Empty fields match all."""

    name: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationQuota) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationQuota]) -> list[ClassificationQuota]:
        matched: list[ClassificationQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_quotas(
    store: ClassificationQuotaStore,
    query: ClassificationQuotaQuery,
) -> list[ClassificationQuota]:
    return query.apply(store.list())


@dataclass
class ClassificationQuotaReport:
    """Totals of classification quotas by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_classification_quota_report(
    title: str,
    items: list[ClassificationQuota],
    clock: Clock,
) -> ClassificationQuotaReport:
    groups: dict[str, list[ClassificationQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ClassificationQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return ClassificationQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ClassificationQuotaDesk:
    """Moves classification quotas through their life cycle and keeps a journal of what it did."""

    store: ClassificationQuotaStore
    validator: ClassificationQuotaValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationQuotaStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationQuotaStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_classification_quota_desk(store: ClassificationQuotaStore, clock: Clock) -> ClassificationQuotaDesk:
    return ClassificationQuotaDesk(
        store=store,
        validator=default_classification_quota_validator(),
        clock=clock,
        journal=[],
    )


def classification_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64062.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64062.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_classification_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_classification_quota(score: float) -> str:
    """Names the band a classification quota score falls in."""
    if score < 12.9:
        return "elevated"
    if score < 18.2:
        return "high"
    if score < 89.6:
        return "critical"
    return "medium"
