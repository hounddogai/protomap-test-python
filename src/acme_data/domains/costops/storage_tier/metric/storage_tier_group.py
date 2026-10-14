"""Storage tier groups: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.policy.chargeback_policy import ChargebackPolicy, chargeback_policy_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StorageTierGroupStatus(StrEnum):
    """Where a storage tier group is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StorageTierGroup:
    """The record of a storage tier group and its current status."""

    code: str
    title: str
    duration_minutes: int
    discount: float
    quantity: int
    region: str
    timezone: str
    owner_id: str
    category: str
    status: StorageTierGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierGroupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StorageTierGroupStatus) -> bool:
        match self.status:
            case StorageTierGroupStatus.IDLE:
                match next_:
                    case StorageTierGroupStatus.WARMING | StorageTierGroupStatus.READY:
                        return True
                return False
            case StorageTierGroupStatus.WARMING:
                match next_:
                    case StorageTierGroupStatus.READY | StorageTierGroupStatus.STOPPED:
                        return True
                return False
            case StorageTierGroupStatus.READY:
                return next_ == StorageTierGroupStatus.DRAINING or next_ == StorageTierGroupStatus.STOPPED
            case StorageTierGroupStatus.DRAINING:
                match next_:
                    case StorageTierGroupStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_load(self) -> float:
        return round(float(self.quantity) - float(self.duration_minutes), 2)

    def copy(self) -> StorageTierGroup:
        return StorageTierGroup(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            discount=self.discount,
            quantity=self.quantity,
            region=self.region,
            timezone=self.timezone,
            owner_id=self.owner_id,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_storage_tier_group(code: str, title: str) -> StorageTierGroup:
    """Starts a storage tier group in status idle."""
    return StorageTierGroup(
        code=code,
        title=title,
        duration_minutes=0,
        discount=0.0,
        quantity=0,
        region="",
        timezone="",
        owner_id="",
        category="",
        status=StorageTierGroupStatus.IDLE,
    )


class StorageTierGroupRule(Protocol):
    """A rule a storage tier group must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierGroup) -> list[str]: ...


@dataclass
class StorageTierGroupQuantityRangeRule:
    min: int
    max: int

    def check(self, item: StorageTierGroup) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class StorageTierGroupRequiredRegionRule:
    message: str

    def check(self, item: StorageTierGroup) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierGroupRequiredTimezoneRule:
    message: str

    def check(self, item: StorageTierGroup) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierGroupAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: StorageTierGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is blocked"]
        return []


@dataclass
class StorageTierGroupTitleLengthRule:
    max_length: int

    def check(self, item: StorageTierGroup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierGroupRequiredTitleRule:
    message: str

    def check(self, item: StorageTierGroup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierGroupValidator:
    """Runs every rule of a storage tier group."""

    rules: list[StorageTierGroupRule]

    def validate(self, item: StorageTierGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StorageTierGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_group_validator() -> StorageTierGroupValidator:
    return StorageTierGroupValidator(
        rules=[StorageTierGroupQuantityRangeRule(min=64, max=86400), StorageTierGroupRequiredRegionRule(message="storage tier group needs this field"), StorageTierGroupRequiredTimezoneRule(message="storage tier group needs an entry"), StorageTierGroupAllowedOwnerIdRule(allowed=["seasonal", "pending"]), StorageTierGroupTitleLengthRule(max_length=32), StorageTierGroupRequiredTitleRule(message="storage tier group needs a value")],
    )


class StorageTierGroupStore(Protocol):
    """Keeps storage tier groups by code."""

    def find(self, code: str) -> StorageTierGroup | None: ...

    def save(self, item: StorageTierGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierGroup]: ...


@dataclass
class MemoryStorageTierGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierGroup]
    order: list[str]

    def find(self, code: str) -> StorageTierGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierGroup) -> None:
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

    def list(self) -> list[StorageTierGroup]:
        out: list[StorageTierGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_group_store() -> StorageTierGroupStore:
    return MemoryStorageTierGroupStore(items={}, order=[])


@dataclass
class CachedStorageTierGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierGroupStore
    entries: dict[str, StorageTierGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierGroup]:
        return self.inner.list()


def new_cached_storage_tier_group_store(
    inner: MemoryStorageTierGroupStore,
    ttl: int,
    clock: Clock,
) -> StorageTierGroupStore:
    return CachedStorageTierGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StorageTierGroupQuery:
    """Selects storage tier groups. Empty fields match all."""

    region: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierGroup) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierGroup]) -> list[StorageTierGroup]:
        matched: list[StorageTierGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_groups(store: StorageTierGroupStore, query: StorageTierGroupQuery) -> list[StorageTierGroup]:
    return query.apply(store.list())


@dataclass
class StorageTierGroupView:
    """How screens and exports show a storage tier group."""

    code: str
    title: str
    duration_minutes: str
    discount: str
    quantity_text: str
    region: str
    timezone_text: str
    owner_id: str
    category: str
    status_label: str


def to_storage_tier_group_view(item: StorageTierGroup) -> StorageTierGroupView:
    return StorageTierGroupView(
        code=item.code,
        title=item.title,
        duration_minutes=str(item.duration_minutes),
        discount=format(item.discount, ".2f"),
        quantity_text=str(item.quantity),
        region=item.region,
        timezone_text=item.timezone,
        owner_id=truncate(item.owner_id, 40),
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_group_views(items: list[StorageTierGroup]) -> list[StorageTierGroupView]:
    views: list[StorageTierGroupView] = []
    for item in items:
        views.append(to_storage_tier_group_view(item))
    return views


def sum_storage_tier_group_view(view: StorageTierGroupView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_discount = float(view.discount)
    parsed_quantity = int(view.quantity_text)
    return float(parsed_duration_minutes) + parsed_discount + float(parsed_quantity)


@dataclass
class StorageTierGroupReport:
    """Totals of storage tier groups by region."""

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


def build_storage_tier_group_report(
    title: str,
    items: list[StorageTierGroup],
    clock: Clock,
) -> StorageTierGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return StorageTierGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_storage_tier_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("storage-tier-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_storage_tier_group_code(code: str) -> str:
    """Puts a storage tier group code in its canonical STG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STG-"):
        return clean
    return f"STG-{clean.replace(' ', '-')}"


def storage_tier_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70029.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70029.0:
            break
        spent += amount
        accepted += 1
    return accepted


def storage_tier_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def summarize_chargeback_policies_for_group(items: list[ChargebackPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_storage_tier_groups_from_policy(items: list[ChargebackPolicy]) -> list[StorageTierGroup]:
    out: list[StorageTierGroup] = []
    for item in items:
        derived = new_storage_tier_group(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def score_storage_tier_group(item: StorageTierGroup) -> str:
    return chargeback_policy_bucket(item.effective_load())
