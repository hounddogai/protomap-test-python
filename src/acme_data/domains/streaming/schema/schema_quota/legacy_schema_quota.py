"""Legacy schema quotas: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacySchemaQuotaStatus(StrEnum):
    """Where a legacy schema quota is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacySchemaQuota:
    """The record of a legacy schema quota and its current status."""

    code: str
    title: str
    budget: float
    pinned: bool
    score: float
    row_count: int
    contact_email: str
    region: str
    name: str
    status: LegacySchemaQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacySchemaQuotaStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacySchemaQuotaStatus) -> bool:
        match self.status:
            case LegacySchemaQuotaStatus.DRAFT:
                return next_ == LegacySchemaQuotaStatus.SUSPENDED
            case LegacySchemaQuotaStatus.PENDING:
                return next_ == LegacySchemaQuotaStatus.SUSPENDED
            case LegacySchemaQuotaStatus.ACTIVE:
                return next_ == LegacySchemaQuotaStatus.SUSPENDED or next_ == LegacySchemaQuotaStatus.CLOSED
            case LegacySchemaQuotaStatus.SUSPENDED:
                match next_:
                    case LegacySchemaQuotaStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacySchemaQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy schema quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy schema quota'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.score + self.budget, 2)

    def copy(self) -> LegacySchemaQuota:
        return LegacySchemaQuota(
            code=self.code,
            title=self.title,
            budget=self.budget,
            pinned=self.pinned,
            score=self.score,
            row_count=self.row_count,
            contact_email=self.contact_email,
            region=self.region,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_legacy_schema_quota(code: str, title: str) -> LegacySchemaQuota:
    """Starts a legacy schema quota in status draft."""
    return LegacySchemaQuota(
        code=code,
        title=title,
        budget=0.0,
        pinned=False,
        score=0.0,
        row_count=0,
        contact_email="",
        region="",
        name="",
        status=LegacySchemaQuotaStatus.DRAFT,
    )


class LegacySchemaQuotaRule(Protocol):
    """A rule a legacy schema quota must pass. Check returns its problems, or none."""

    def check(self, item: LegacySchemaQuota) -> list[str]: ...


@dataclass
class LegacySchemaQuotaRowCountRangeRule:
    min: int
    max: int

    def check(self, item: LegacySchemaQuota) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class LegacySchemaQuotaRequiredCodeRule:
    message: str

    def check(self, item: LegacySchemaQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacySchemaQuotaRequiredContactEmailRule:
    message: str

    def check(self, item: LegacySchemaQuota) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacySchemaQuotaBudgetRangeRule:
    min: float
    max: float

    def check(self, item: LegacySchemaQuota) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class LegacySchemaQuotaCodePrefixRule:
    prefix: str

    def check(self, item: LegacySchemaQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacySchemaQuotaValidator:
    """Runs every rule of a legacy schema quota."""

    rules: list[LegacySchemaQuotaRule]

    def validate(self, item: LegacySchemaQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacySchemaQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacySchemaQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_schema_quota_validator() -> LegacySchemaQuotaValidator:
    return LegacySchemaQuotaValidator(
        rules=[LegacySchemaQuotaRowCountRangeRule(min=64, max=1000), LegacySchemaQuotaRequiredCodeRule(message="legacy schema quota needs an entry"), LegacySchemaQuotaRequiredContactEmailRule(message="legacy schema quota needs a value"), LegacySchemaQuotaBudgetRangeRule(min=7.1, max=3393.1), LegacySchemaQuotaCodePrefixRule(prefix="X")],
    )


class LegacySchemaQuotaStore(Protocol):
    """Keeps legacy schema quotas by code."""

    def find(self, code: str) -> LegacySchemaQuota | None: ...

    def save(self, item: LegacySchemaQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacySchemaQuota]: ...


@dataclass
class MemoryLegacySchemaQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacySchemaQuota]
    order: list[str]

    def find(self, code: str) -> LegacySchemaQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacySchemaQuota) -> None:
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

    def list(self) -> list[LegacySchemaQuota]:
        out: list[LegacySchemaQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_schema_quota_store() -> LegacySchemaQuotaStore:
    return MemoryLegacySchemaQuotaStore(items={}, order=[])


@dataclass
class CachedLegacySchemaQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacySchemaQuotaStore
    entries: dict[str, LegacySchemaQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacySchemaQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacySchemaQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacySchemaQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacySchemaQuota]:
        return self.inner.list()


def new_cached_legacy_schema_quota_store(
    inner: MemoryLegacySchemaQuotaStore,
    ttl: int,
    clock: Clock,
) -> LegacySchemaQuotaStore:
    return CachedLegacySchemaQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class LegacySchemaQuotaQuery:
    """Selects legacy schema quotas. Empty fields match all."""

    region: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacySchemaQuota) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacySchemaQuota]) -> list[LegacySchemaQuota]:
        matched: list[LegacySchemaQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_schema_quotas(
    store: LegacySchemaQuotaStore,
    query: LegacySchemaQuotaQuery,
) -> list[LegacySchemaQuota]:
    return query.apply(store.list())


@dataclass
class LegacySchemaQuotaReport:
    """Totals of legacy schema quotas by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_legacy_schema_quota_report(
    title: str,
    items: list[LegacySchemaQuota],
    clock: Clock,
) -> LegacySchemaQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return LegacySchemaQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacySchemaQuotaManager:
    """Moves legacy schema quotas through their life cycle and keeps a journal of what it did."""

    store: LegacySchemaQuotaStore
    validator: LegacySchemaQuotaValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy schema quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacySchemaQuotaStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy schema quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacySchemaQuotaStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_legacy_schema_quota_manager(store: LegacySchemaQuotaStore, clock: Clock) -> LegacySchemaQuotaManager:
    return LegacySchemaQuotaManager(
        store=store,
        validator=default_legacy_schema_quota_validator(),
        clock=clock,
        journal=[],
    )


def merge_legacy_schema_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_schema_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def legacy_schema_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99966.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99966.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_legacy_schema_quota_code(code: str) -> str:
    """Puts a legacy schema quota code in its canonical LSQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LSQ-"):
        return clean
    return f"LSQ-{clean.replace(' ', '-')}"
