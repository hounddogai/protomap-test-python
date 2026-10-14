"""Global cell run quotas: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class GlobalCellRunQuotaStatus(StrEnum):
    """Where a global cell run quota is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalCellRunQuota:
    """One global cell run quota, with what the planners need to act on it."""

    code: str
    name: str
    column: str
    priority: int
    limit: int
    category: str
    dataset_id: str
    visible: bool
    status: GlobalCellRunQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCellRunQuotaStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalCellRunQuotaStatus) -> bool:
        match self.status:
            case GlobalCellRunQuotaStatus.IDLE:
                return next_ == GlobalCellRunQuotaStatus.READY or next_ == GlobalCellRunQuotaStatus.STOPPED
            case GlobalCellRunQuotaStatus.WARMING:
                return next_ == GlobalCellRunQuotaStatus.READY or next_ == GlobalCellRunQuotaStatus.DRAINING
            case GlobalCellRunQuotaStatus.READY:
                match next_:
                    case GlobalCellRunQuotaStatus.DRAINING | GlobalCellRunQuotaStatus.STOPPED:
                        return True
                return False
            case GlobalCellRunQuotaStatus.DRAINING:
                match next_:
                    case GlobalCellRunQuotaStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalCellRunQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global cell run quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global cell run quota'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.priority) * float(self.limit), 2)

    def copy(self) -> GlobalCellRunQuota:
        return GlobalCellRunQuota(
            code=self.code,
            name=self.name,
            column=self.column,
            priority=self.priority,
            limit=self.limit,
            category=self.category,
            dataset_id=self.dataset_id,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_global_cell_run_quota(code: str, name: str) -> GlobalCellRunQuota:
    """Starts a global cell run quota in status idle."""
    return GlobalCellRunQuota(
        code=code,
        name=name,
        column="",
        priority=0,
        limit=0,
        category="",
        dataset_id="",
        visible=False,
        status=GlobalCellRunQuotaStatus.IDLE,
    )


class GlobalCellRunQuotaRule(Protocol):
    """A rule a global cell run quota must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCellRunQuota) -> list[str]: ...


@dataclass
class GlobalCellRunQuotaAllowedNameRule:
    allowed: list[str]

    def check(self, item: GlobalCellRunQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is missing"]
        return []


@dataclass
class GlobalCellRunQuotaCategoryLengthRule:
    max_length: int

    def check(self, item: GlobalCellRunQuota) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCellRunQuotaLimitRangeRule:
    min: int
    max: int

    def check(self, item: GlobalCellRunQuota) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class GlobalCellRunQuotaValidator:
    """Runs every rule of a global cell run quota."""

    rules: list[GlobalCellRunQuotaRule]

    def validate(self, item: GlobalCellRunQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalCellRunQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCellRunQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_cell_run_quota_validator() -> GlobalCellRunQuotaValidator:
    return GlobalCellRunQuotaValidator(
        rules=[GlobalCellRunQuotaAllowedNameRule(allowed=["rolling", "global"]), GlobalCellRunQuotaCategoryLengthRule(max_length=64), GlobalCellRunQuotaLimitRangeRule(min=255, max=86400)],
    )


class GlobalCellRunQuotaStore(Protocol):
    """Keeps global cell run quotas by code."""

    def find(self, code: str) -> GlobalCellRunQuota | None: ...

    def save(self, item: GlobalCellRunQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalCellRunQuota]: ...


@dataclass
class MemoryGlobalCellRunQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalCellRunQuota]
    order: list[str]

    def find(self, code: str) -> GlobalCellRunQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalCellRunQuota) -> None:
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

    def list(self) -> list[GlobalCellRunQuota]:
        out: list[GlobalCellRunQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_cell_run_quota_store() -> GlobalCellRunQuotaStore:
    return MemoryGlobalCellRunQuotaStore(items={}, order=[])


@dataclass
class CachedGlobalCellRunQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalCellRunQuotaStore
    entries: dict[str, GlobalCellRunQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalCellRunQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalCellRunQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalCellRunQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalCellRunQuota]:
        return self.inner.list()


def new_cached_global_cell_run_quota_store(
    inner: MemoryGlobalCellRunQuotaStore,
    ttl: int,
    clock: Clock,
) -> GlobalCellRunQuotaStore:
    return CachedGlobalCellRunQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalCellRunQuotaQuery:
    """Selects global cell run quotas. Empty fields match all."""

    category: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalCellRunQuota) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalCellRunQuota]) -> list[GlobalCellRunQuota]:
        matched: list[GlobalCellRunQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_cell_run_quotas(
    store: GlobalCellRunQuotaStore,
    query: GlobalCellRunQuotaQuery,
) -> list[GlobalCellRunQuota]:
    return query.apply(store.list())


@dataclass
class GlobalCellRunQuotaView:
    """How screens and exports show a global cell run quota."""

    code_text: str
    name: str
    column_text: str
    priority: str
    limit: str
    category: str
    dataset_id_text: str
    visible_text: str
    status_label: str


def to_global_cell_run_quota_view(item: GlobalCellRunQuota) -> GlobalCellRunQuotaView:
    return GlobalCellRunQuotaView(
        code_text=item.code,
        name=item.name,
        column_text=truncate(item.column, 80),
        priority=str(item.priority),
        limit=str(item.limit),
        category=item.category,
        dataset_id_text=item.dataset_id,
        visible_text=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_global_cell_run_quota_views(items: list[GlobalCellRunQuota]) -> list[GlobalCellRunQuotaView]:
    views: list[GlobalCellRunQuotaView] = []
    for item in items:
        views.append(to_global_cell_run_quota_view(item))
    return views


def sum_global_cell_run_quota_view(view: GlobalCellRunQuotaView) -> float:
    parsed_priority = int(view.priority)
    parsed_limit = int(view.limit)
    return float(parsed_priority) + float(parsed_limit)


def merge_global_cell_run_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_cell_run_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3148.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3148.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_cell_run_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
