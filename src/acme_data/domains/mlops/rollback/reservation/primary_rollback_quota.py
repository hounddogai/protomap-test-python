"""Primary rollback quotas: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class PrimaryRollbackQuotaStatus(StrEnum):
    """Where a primary rollback quota is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryRollbackQuota:
    """The record of a primary rollback quota and its current status."""

    code: str
    title: str
    quantity: int
    null_ratio: float
    sample_rate: float
    ceiling: float
    limit: int
    status: PrimaryRollbackQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryRollbackQuotaStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryRollbackQuotaStatus) -> bool:
        match self.status:
            case PrimaryRollbackQuotaStatus.PLANNED:
                return next_ == PrimaryRollbackQuotaStatus.IN_PROGRESS or next_ == PrimaryRollbackQuotaStatus.CANCELLED
            case PrimaryRollbackQuotaStatus.SCHEDULED:
                match next_:
                    case PrimaryRollbackQuotaStatus.IN_PROGRESS | PrimaryRollbackQuotaStatus.CANCELLED:
                        return True
                return False
            case PrimaryRollbackQuotaStatus.IN_PROGRESS:
                return next_ == PrimaryRollbackQuotaStatus.COMPLETED
            case PrimaryRollbackQuotaStatus.COMPLETED:
                return next_ == PrimaryRollbackQuotaStatus.CANCELLED
        return False

    def move_to(self, next_: PrimaryRollbackQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary rollback quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_total(self) -> float:
        return round(float(self.quantity) + self.null_ratio, 2)

    def copy(self) -> PrimaryRollbackQuota:
        return PrimaryRollbackQuota(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            null_ratio=self.null_ratio,
            sample_rate=self.sample_rate,
            ceiling=self.ceiling,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_rollback_quota(code: str, title: str) -> PrimaryRollbackQuota:
    """Starts a primary rollback quota in status planned."""
    return PrimaryRollbackQuota(
        code=code,
        title=title,
        quantity=0,
        null_ratio=0.0,
        sample_rate=0.0,
        ceiling=0.0,
        limit=0,
        status=PrimaryRollbackQuotaStatus.PLANNED,
    )


class PrimaryRollbackQuotaRule(Protocol):
    """A rule a primary rollback quota must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryRollbackQuota) -> list[str]: ...


@dataclass
class PrimaryRollbackQuotaSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryRollbackQuota) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class PrimaryRollbackQuotaCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryRollbackQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryRollbackQuotaRequiredCodeRule:
    message: str

    def check(self, item: PrimaryRollbackQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRollbackQuotaAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PrimaryRollbackQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class PrimaryRollbackQuotaValidator:
    """Runs every rule of a primary rollback quota."""

    rules: list[PrimaryRollbackQuotaRule]

    def validate(self, item: PrimaryRollbackQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryRollbackQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryRollbackQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_rollback_quota_validator() -> PrimaryRollbackQuotaValidator:
    return PrimaryRollbackQuotaValidator(
        rules=[PrimaryRollbackQuotaSampleRateRangeRule(min=2.6, max=2559.4), PrimaryRollbackQuotaCodePrefixRule(prefix="ACM"), PrimaryRollbackQuotaRequiredCodeRule(message="primary rollback quota needs a value"), PrimaryRollbackQuotaAllowedCodeRule(allowed=["weighted", "batched", "seasonal"])],
    )


class PrimaryRollbackQuotaStore(Protocol):
    """Keeps primary rollback quotas by code."""

    def find(self, code: str) -> PrimaryRollbackQuota | None: ...

    def save(self, item: PrimaryRollbackQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryRollbackQuota]: ...


@dataclass
class MemoryPrimaryRollbackQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryRollbackQuota]
    order: list[str]

    def find(self, code: str) -> PrimaryRollbackQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryRollbackQuota) -> None:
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

    def list(self) -> list[PrimaryRollbackQuota]:
        out: list[PrimaryRollbackQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_rollback_quota_store() -> PrimaryRollbackQuotaStore:
    return MemoryPrimaryRollbackQuotaStore(items={}, order=[])


@dataclass
class CachedPrimaryRollbackQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryRollbackQuotaStore
    entries: dict[str, PrimaryRollbackQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryRollbackQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryRollbackQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryRollbackQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryRollbackQuota]:
        return self.inner.list()


def new_cached_primary_rollback_quota_store(
    inner: MemoryPrimaryRollbackQuotaStore,
    ttl: int,
    clock: Clock,
) -> PrimaryRollbackQuotaStore:
    return CachedPrimaryRollbackQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryRollbackQuotaQuery:
    """Selects primary rollback quotas. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryRollbackQuota) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryRollbackQuota]) -> list[PrimaryRollbackQuota]:
        matched: list[PrimaryRollbackQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_rollback_quotas(
    store: PrimaryRollbackQuotaStore,
    query: PrimaryRollbackQuotaQuery,
) -> list[PrimaryRollbackQuota]:
    return query.apply(store.list())


@dataclass
class PrimaryRollbackQuotaView:
    """How screens and exports show a primary rollback quota."""

    code_text: str
    title: str
    quantity: str
    null_ratio: str
    sample_rate: str
    ceiling: str
    limit: str
    status_label: str


def to_primary_rollback_quota_view(item: PrimaryRollbackQuota) -> PrimaryRollbackQuotaView:
    return PrimaryRollbackQuotaView(
        code_text=item.code,
        title=truncate(item.title, 64),
        quantity=str(item.quantity),
        null_ratio=format(item.null_ratio, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_primary_rollback_quota_views(items: list[PrimaryRollbackQuota]) -> list[PrimaryRollbackQuotaView]:
    views: list[PrimaryRollbackQuotaView] = []
    for item in items:
        views.append(to_primary_rollback_quota_view(item))
    return views


def sum_primary_rollback_quota_view(view: PrimaryRollbackQuotaView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_null_ratio = float(view.null_ratio)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_quantity) + parsed_null_ratio + parsed_sample_rate


@dataclass
class PrimaryRollbackQuotaWorkflow:
    """Moves primary rollback quotas through their life cycle and keeps a journal of what it did."""

    store: PrimaryRollbackQuotaStore
    validator: PrimaryRollbackQuotaValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary rollback quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryRollbackQuotaStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary rollback quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryRollbackQuotaStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_primary_rollback_quota_workflow(
    store: PrimaryRollbackQuotaStore,
    clock: Clock,
) -> PrimaryRollbackQuotaWorkflow:
    return PrimaryRollbackQuotaWorkflow(
        store=store,
        validator=default_primary_rollback_quota_validator(),
        clock=clock,
        journal=[],
    )


def primary_rollback_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def primary_rollback_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54863.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54863.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_primary_rollback_quota_code(code: str) -> str:
    """Puts a primary rollback quota code in its canonical PRQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PRQ-"):
        return clean
    return f"PRQ-{clean.replace(' ', '-')}"
