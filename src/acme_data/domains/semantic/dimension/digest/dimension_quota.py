"""Dimension quotas: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DimensionQuotaStatus(StrEnum):
    """Where a dimension quota is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DimensionQuota:
    """A dimension quota as the dimension team keeps it."""

    code: str
    name: str
    grace_days: int
    notes: str
    approved: bool
    minimum: float
    ratio: float
    description: str
    status: DimensionQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionQuotaStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DimensionQuotaStatus) -> bool:
        match self.status:
            case DimensionQuotaStatus.PROPOSED:
                match next_:
                    case DimensionQuotaStatus.REJECTED:
                        return True
                return False
            case DimensionQuotaStatus.APPROVED:
                match next_:
                    case DimensionQuotaStatus.REJECTED:
                        return True
                return False
            case DimensionQuotaStatus.REJECTED:
                match next_:
                    case DimensionQuotaStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_total(self) -> float:
        return round(self.minimum + self.ratio, 2)

    def copy(self) -> DimensionQuota:
        return DimensionQuota(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            notes=self.notes,
            approved=self.approved,
            minimum=self.minimum,
            ratio=self.ratio,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_dimension_quota(code: str, name: str) -> DimensionQuota:
    """Starts a dimension quota in status proposed."""
    return DimensionQuota(
        code=code,
        name=name,
        grace_days=0,
        notes="",
        approved=False,
        minimum=0.0,
        ratio=0.0,
        description="",
        status=DimensionQuotaStatus.PROPOSED,
    )


class DimensionQuotaRule(Protocol):
    """A rule a dimension quota must pass. Check returns its problems, or none."""

    def check(self, item: DimensionQuota) -> list[str]: ...


@dataclass
class DimensionQuotaNotesLengthRule:
    max_length: int

    def check(self, item: DimensionQuota) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionQuotaGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: DimensionQuota) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class DimensionQuotaRequiredCodeRule:
    message: str

    def check(self, item: DimensionQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionQuotaCodeLengthRule:
    max_length: int

    def check(self, item: DimensionQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionQuotaApprovedGuardRule:
    limit: int

    def check(self, item: DimensionQuota) -> list[str]:
        if item.approved and item.grace_days > self.limit:
            return [f"grace days {item.grace_days} exceeds {self.limit} while approved"]
        return []


@dataclass
class DimensionQuotaValidator:
    """Runs every rule of a dimension quota."""

    rules: list[DimensionQuotaRule]

    def validate(self, item: DimensionQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DimensionQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_quota_validator() -> DimensionQuotaValidator:
    return DimensionQuotaValidator(
        rules=[DimensionQuotaNotesLengthRule(max_length=120), DimensionQuotaGraceDaysRangeRule(min=64, max=1000), DimensionQuotaRequiredCodeRule(message="dimension quota needs an entry"), DimensionQuotaCodeLengthRule(max_length=1000), DimensionQuotaApprovedGuardRule(limit=80)],
    )


class DimensionQuotaStore(Protocol):
    """Keeps dimension quotas by code."""

    def find(self, code: str) -> DimensionQuota | None: ...

    def save(self, item: DimensionQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionQuota]: ...


@dataclass
class MemoryDimensionQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionQuota]
    order: list[str]

    def find(self, code: str) -> DimensionQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionQuota) -> None:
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

    def list(self) -> list[DimensionQuota]:
        out: list[DimensionQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_quota_store() -> DimensionQuotaStore:
    return MemoryDimensionQuotaStore(items={}, order=[])


@dataclass
class CachedDimensionQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionQuotaStore
    entries: dict[str, DimensionQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionQuota]:
        return self.inner.list()


def new_cached_dimension_quota_store(
    inner: MemoryDimensionQuotaStore,
    ttl: int,
    clock: Clock,
) -> DimensionQuotaStore:
    return CachedDimensionQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionQuotaQuery:
    """Selects dimension quotas. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionQuota) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionQuota]) -> list[DimensionQuota]:
        matched: list[DimensionQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_quotas(store: DimensionQuotaStore, query: DimensionQuotaQuery) -> list[DimensionQuota]:
    return query.apply(store.list())


@dataclass
class DimensionQuotaView:
    """How screens and exports show a dimension quota."""

    code_text: str
    name: str
    grace_days_text: str
    notes: str
    approved_text: str
    minimum: str
    ratio: str
    description: str
    status_label: str


def to_dimension_quota_view(item: DimensionQuota) -> DimensionQuotaView:
    return DimensionQuotaView(
        code_text=item.code,
        name=item.name,
        grace_days_text=str(item.grace_days),
        notes=item.notes,
        approved_text=f"{item.approved}",
        minimum=format(item.minimum, ".2f"),
        ratio=format(item.ratio, ".2f"),
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_dimension_quota_views(items: list[DimensionQuota]) -> list[DimensionQuotaView]:
    views: list[DimensionQuotaView] = []
    for item in items:
        views.append(to_dimension_quota_view(item))
    return views


def sum_dimension_quota_view(view: DimensionQuotaView) -> float:
    parsed_grace_days = int(view.grace_days_text)
    parsed_minimum = float(view.minimum)
    parsed_ratio = float(view.ratio)
    return float(parsed_grace_days) + parsed_minimum + parsed_ratio


@dataclass
class DimensionQuotaDesk:
    """Moves dimension quotas through their life cycle and keeps a journal of what it did."""

    store: DimensionQuotaStore
    validator: DimensionQuotaValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(DimensionQuotaStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DimensionQuotaStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_dimension_quota_desk(store: DimensionQuotaStore, clock: Clock) -> DimensionQuotaDesk:
    return DimensionQuotaDesk(store=store, validator=default_dimension_quota_validator(), clock=clock, journal=[])


def dimension_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.66
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_dimension_quota_code(code: str) -> str:
    """Puts a dimension quota code in its canonical DQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DQ-"):
        return clean
    return f"DQ-{clean.replace(' ', '-')}"


def probe_dimension_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dimension-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
