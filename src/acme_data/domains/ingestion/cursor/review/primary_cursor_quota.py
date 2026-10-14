"""Primary cursor quotas: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.cursor_digest.capped_cursor_segment import CappedCursorSegment
from acme_data.domains.ingestion.cursor.cursor_digest.weighted_cursor_record import classify_weighted_cursor_record
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PrimaryCursorQuotaStatus(StrEnum):
    """Where a primary cursor quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryCursorQuota:
    """A primary cursor quota as the cursor team keeps it."""

    code: str
    name: str
    rate: float
    active: bool
    margin: float
    job_id: str
    null_ratio: float
    approved: bool
    status: PrimaryCursorQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCursorQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCursorQuotaStatus) -> bool:
        match self.status:
            case PrimaryCursorQuotaStatus.REQUESTED:
                match next_:
                    case PrimaryCursorQuotaStatus.GRANTED | PrimaryCursorQuotaStatus.EXPIRED:
                        return True
                return False
            case PrimaryCursorQuotaStatus.GRANTED:
                return next_ == PrimaryCursorQuotaStatus.REVOKED
            case PrimaryCursorQuotaStatus.REVOKED:
                return next_ == PrimaryCursorQuotaStatus.EXPIRED
        return False

    def move_to(self, next_: PrimaryCursorQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary cursor quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_load(self) -> float:
        return round(self.null_ratio * self.rate, 2)

    def copy(self) -> PrimaryCursorQuota:
        return PrimaryCursorQuota(
            code=self.code,
            name=self.name,
            rate=self.rate,
            active=self.active,
            margin=self.margin,
            job_id=self.job_id,
            null_ratio=self.null_ratio,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_cursor_quota(code: str, name: str) -> PrimaryCursorQuota:
    """Starts a primary cursor quota in status requested."""
    return PrimaryCursorQuota(
        code=code,
        name=name,
        rate=0.0,
        active=False,
        margin=0.0,
        job_id="",
        null_ratio=0.0,
        approved=False,
        status=PrimaryCursorQuotaStatus.REQUESTED,
    )


class PrimaryCursorQuotaRule(Protocol):
    """A rule a primary cursor quota must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCursorQuota) -> list[str]: ...


@dataclass
class PrimaryCursorQuotaNameLengthRule:
    max_length: int

    def check(self, item: PrimaryCursorQuota) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCursorQuotaActiveGuardRule:
    limit: float

    def check(self, item: PrimaryCursorQuota) -> list[str]:
        if item.active and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while active"]
        return []


@dataclass
class PrimaryCursorQuotaCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryCursorQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCursorQuotaAllowedNameRule:
    allowed: list[str]

    def check(self, item: PrimaryCursorQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is out of range"]
        return []


@dataclass
class PrimaryCursorQuotaRequiredNameRule:
    message: str

    def check(self, item: PrimaryCursorQuota) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCursorQuotaValidator:
    """Runs every rule of a primary cursor quota."""

    rules: list[PrimaryCursorQuotaRule]

    def validate(self, item: PrimaryCursorQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryCursorQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCursorQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_cursor_quota_validator() -> PrimaryCursorQuotaValidator:
    return PrimaryCursorQuotaValidator(
        rules=[PrimaryCursorQuotaNameLengthRule(max_length=3600), PrimaryCursorQuotaActiveGuardRule(limit=6.2), PrimaryCursorQuotaCodeLengthRule(max_length=80), PrimaryCursorQuotaAllowedNameRule(allowed=["primary", "legacy", "primary"]), PrimaryCursorQuotaRequiredNameRule(message="primary cursor quota needs this field")],
    )


class PrimaryCursorQuotaStore(Protocol):
    """Keeps primary cursor quotas by code."""

    def find(self, code: str) -> PrimaryCursorQuota | None: ...

    def save(self, item: PrimaryCursorQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryCursorQuota]: ...


@dataclass
class MemoryPrimaryCursorQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryCursorQuota]
    order: list[str]

    def find(self, code: str) -> PrimaryCursorQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryCursorQuota) -> None:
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

    def list(self) -> list[PrimaryCursorQuota]:
        out: list[PrimaryCursorQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_cursor_quota_store() -> PrimaryCursorQuotaStore:
    return MemoryPrimaryCursorQuotaStore(items={}, order=[])


@dataclass
class CachedPrimaryCursorQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryCursorQuotaStore
    entries: dict[str, PrimaryCursorQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryCursorQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryCursorQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryCursorQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryCursorQuota]:
        return self.inner.list()


def new_cached_primary_cursor_quota_store(
    inner: MemoryPrimaryCursorQuotaStore,
    ttl: int,
    clock: Clock,
) -> PrimaryCursorQuotaStore:
    return CachedPrimaryCursorQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryCursorQuotaQuery:
    """Selects primary cursor quotas. Empty fields match all."""

    name: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryCursorQuota) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryCursorQuota]) -> list[PrimaryCursorQuota]:
        matched: list[PrimaryCursorQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_cursor_quotas(
    store: PrimaryCursorQuotaStore,
    query: PrimaryCursorQuotaQuery,
) -> list[PrimaryCursorQuota]:
    return query.apply(store.list())


@dataclass
class PrimaryCursorQuotaView:
    """How screens and exports show a primary cursor quota."""

    code: str
    name: str
    rate: str
    active_text: str
    margin: str
    job_id: str
    null_ratio: str
    approved_text: str
    status_label: str


def to_primary_cursor_quota_view(item: PrimaryCursorQuota) -> PrimaryCursorQuotaView:
    return PrimaryCursorQuotaView(
        code=item.code,
        name=item.name,
        rate=format(item.rate, ".2f"),
        active_text=f"{item.active}",
        margin=format(item.margin, ".2f"),
        job_id=item.job_id,
        null_ratio=format(item.null_ratio, ".2f"),
        approved_text=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_primary_cursor_quota_views(items: list[PrimaryCursorQuota]) -> list[PrimaryCursorQuotaView]:
    views: list[PrimaryCursorQuotaView] = []
    for item in items:
        views.append(to_primary_cursor_quota_view(item))
    return views


def sum_primary_cursor_quota_view(view: PrimaryCursorQuotaView) -> float:
    parsed_rate = float(view.rate)
    parsed_margin = float(view.margin)
    parsed_null_ratio = float(view.null_ratio)
    return parsed_rate + parsed_margin + parsed_null_ratio


@dataclass
class PrimaryCursorQuotaDesk:
    """Moves primary cursor quotas through their life cycle and keeps a journal of what it did."""

    store: PrimaryCursorQuotaStore
    validator: PrimaryCursorQuotaValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary cursor quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryCursorQuotaStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary cursor quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryCursorQuotaStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_primary_cursor_quota_desk(store: PrimaryCursorQuotaStore, clock: Clock) -> PrimaryCursorQuotaDesk:
    return PrimaryCursorQuotaDesk(
        store=store,
        validator=default_primary_cursor_quota_validator(),
        clock=clock,
        journal=[],
    )


def normalize_primary_cursor_quota_code(code: str) -> str:
    """Puts a primary cursor quota code in its canonical PCQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCQ-"):
        return clean
    return f"PCQ-{clean.replace(' ', '-')}"


def merge_primary_cursor_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_cursor_quota_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_capped_cursor_segments_for_quota(items: list[CappedCursorSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_primary_cursor_quotas_from_segment(items: list[CappedCursorSegment]) -> list[PrimaryCursorQuota]:
    out: list[PrimaryCursorQuota] = []
    for item in items:
        derived = new_primary_cursor_quota(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_primary_cursor_quota(item: PrimaryCursorQuota) -> str:
    return classify_weighted_cursor_record(item.net_load())
