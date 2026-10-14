"""Primary partition plan summaries: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PrimaryPartitionPlanSummaryStatus(StrEnum):
    """Where a primary partition plan summary is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryPartitionPlanSummary:
    """One primary partition plan summary, with what the planners need to act on it."""

    code: str
    label: str
    description: str
    cost: float
    region: str
    bytes_scanned: int
    attributes: dict[str, str]
    watermark: int
    discount: float
    revision: int
    title: str
    status: PrimaryPartitionPlanSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryPartitionPlanSummaryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryPartitionPlanSummaryStatus) -> bool:
        match self.status:
            case PrimaryPartitionPlanSummaryStatus.DRAFT:
                return next_ == PrimaryPartitionPlanSummaryStatus.PENDING or next_ == PrimaryPartitionPlanSummaryStatus.ACTIVE
            case PrimaryPartitionPlanSummaryStatus.PENDING:
                match next_:
                    case PrimaryPartitionPlanSummaryStatus.SUSPENDED:
                        return True
                return False
            case PrimaryPartitionPlanSummaryStatus.ACTIVE:
                match next_:
                    case PrimaryPartitionPlanSummaryStatus.SUSPENDED | PrimaryPartitionPlanSummaryStatus.CLOSED:
                        return True
                return False
            case PrimaryPartitionPlanSummaryStatus.SUSPENDED:
                return next_ == PrimaryPartitionPlanSummaryStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryPartitionPlanSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary partition plan summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(float(self.watermark) + self.discount, 2)

    def copy(self) -> PrimaryPartitionPlanSummary:
        return PrimaryPartitionPlanSummary(
            code=self.code,
            label=self.label,
            description=self.description,
            cost=self.cost,
            region=self.region,
            bytes_scanned=self.bytes_scanned,
            attributes=self.attributes,
            watermark=self.watermark,
            discount=self.discount,
            revision=self.revision,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_primary_partition_plan_summary(code: str, label: str) -> PrimaryPartitionPlanSummary:
    """Starts a primary partition plan summary in status draft."""
    return PrimaryPartitionPlanSummary(
        code=code,
        label=label,
        description="",
        cost=0.0,
        region="",
        bytes_scanned=0,
        attributes={},
        watermark=0,
        discount=0.0,
        revision=0,
        title="",
        status=PrimaryPartitionPlanSummaryStatus.DRAFT,
    )


class PrimaryPartitionPlanSummaryRule(Protocol):
    """A rule a primary partition plan summary must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryPartitionPlanSummary) -> list[str]: ...


@dataclass
class PrimaryPartitionPlanSummaryCostRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryPartitionPlanSummary) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class PrimaryPartitionPlanSummaryRequiredRegionRule:
    message: str

    def check(self, item: PrimaryPartitionPlanSummary) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryPartitionPlanSummaryCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryPartitionPlanSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryPartitionPlanSummaryValidator:
    """Runs every rule of a primary partition plan summary."""

    rules: list[PrimaryPartitionPlanSummaryRule]

    def validate(self, item: PrimaryPartitionPlanSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryPartitionPlanSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryPartitionPlanSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_partition_plan_summary_validator() -> PrimaryPartitionPlanSummaryValidator:
    return PrimaryPartitionPlanSummaryValidator(
        rules=[PrimaryPartitionPlanSummaryCostRangeRule(min=5.2, max=2807.7), PrimaryPartitionPlanSummaryRequiredRegionRule(message="primary partition plan summary needs this field"), PrimaryPartitionPlanSummaryCodePrefixRule(prefix="OPS")],
    )


class PrimaryPartitionPlanSummaryStore(Protocol):
    """Keeps primary partition plan summaries by code."""

    def find(self, code: str) -> PrimaryPartitionPlanSummary | None: ...

    def save(self, item: PrimaryPartitionPlanSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryPartitionPlanSummary]: ...


@dataclass
class MemoryPrimaryPartitionPlanSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryPartitionPlanSummary]
    order: list[str]

    def find(self, code: str) -> PrimaryPartitionPlanSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryPartitionPlanSummary) -> None:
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

    def list(self) -> list[PrimaryPartitionPlanSummary]:
        out: list[PrimaryPartitionPlanSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_partition_plan_summary_store() -> PrimaryPartitionPlanSummaryStore:
    return MemoryPrimaryPartitionPlanSummaryStore(items={}, order=[])


@dataclass
class CachedPrimaryPartitionPlanSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryPartitionPlanSummaryStore
    entries: dict[str, PrimaryPartitionPlanSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryPartitionPlanSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryPartitionPlanSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryPartitionPlanSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryPartitionPlanSummary]:
        return self.inner.list()


def new_cached_primary_partition_plan_summary_store(
    inner: MemoryPrimaryPartitionPlanSummaryStore,
    ttl: int,
    clock: Clock,
) -> PrimaryPartitionPlanSummaryStore:
    return CachedPrimaryPartitionPlanSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryPartitionPlanSummaryQuery:
    """Selects primary partition plan summaries. Empty fields match all."""

    region: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryPartitionPlanSummary) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryPartitionPlanSummary]) -> list[PrimaryPartitionPlanSummary]:
        matched: list[PrimaryPartitionPlanSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_partition_plan_summaries(
    store: PrimaryPartitionPlanSummaryStore,
    query: PrimaryPartitionPlanSummaryQuery,
) -> list[PrimaryPartitionPlanSummary]:
    return query.apply(store.list())


@dataclass
class PrimaryPartitionPlanSummaryView:
    """How screens and exports show a primary partition plan summary."""

    code_text: str
    label: str
    description: str
    cost: str
    region_text: str
    bytes_scanned: str
    watermark_text: str
    discount: str
    revision: str
    title: str
    status_label: str


def to_primary_partition_plan_summary_view(item: PrimaryPartitionPlanSummary) -> PrimaryPartitionPlanSummaryView:
    return PrimaryPartitionPlanSummaryView(
        code_text=item.code,
        label=truncate(item.label, 120),
        description=item.description,
        cost=format(item.cost, ".2f"),
        region_text=item.region,
        bytes_scanned=str(item.bytes_scanned),
        watermark_text=str(item.watermark),
        discount=format(item.discount, ".2f"),
        revision=str(item.revision),
        title=truncate(item.title, 64),
        status_label=f"{item.status}".upper(),
    )


def to_primary_partition_plan_summary_views(
    items: list[PrimaryPartitionPlanSummary],
) -> list[PrimaryPartitionPlanSummaryView]:
    views: list[PrimaryPartitionPlanSummaryView] = []
    for item in items:
        views.append(to_primary_partition_plan_summary_view(item))
    return views


def sum_primary_partition_plan_summary_view(view: PrimaryPartitionPlanSummaryView) -> float:
    parsed_cost = float(view.cost)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_watermark = int(view.watermark_text)
    return parsed_cost + float(parsed_bytes_scanned) + float(parsed_watermark)


@dataclass
class PrimaryPartitionPlanSummaryManager:
    """Moves primary partition plan summaries through their life cycle and keeps a journal of what it did."""

    store: PrimaryPartitionPlanSummaryStore
    validator: PrimaryPartitionPlanSummaryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary partition plan summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryPartitionPlanSummaryStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary partition plan summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryPartitionPlanSummaryStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_primary_partition_plan_summary_manager(
    store: PrimaryPartitionPlanSummaryStore,
    clock: Clock,
) -> PrimaryPartitionPlanSummaryManager:
    return PrimaryPartitionPlanSummaryManager(
        store=store,
        validator=default_primary_partition_plan_summary_validator(),
        clock=clock,
        journal=[],
    )


def normalize_primary_partition_plan_summary_code(code: str) -> str:
    """Puts a primary partition plan summary code in its canonical PPPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPPS-"):
        return clean
    return f"PPPS-{clean.replace(' ', '-')}"


def primary_partition_plan_summary_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
