"""Regional domain slots: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.budget.global_tag_policy_budget import (
    GlobalTagPolicyBudget,
    global_tag_policy_budget_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalDomainSlotStatus(StrEnum):
    """Where a regional domain slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalDomainSlot:
    """A regional domain slot. Its code is unique within a tenant."""

    code: str
    label: str
    window_days: int
    name: str
    column: str
    dataset_id: str
    retries: int
    summary: str
    status: RegionalDomainSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalDomainSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalDomainSlotStatus) -> bool:
        match self.status:
            case RegionalDomainSlotStatus.DRAFT:
                match next_:
                    case RegionalDomainSlotStatus.PENDING | RegionalDomainSlotStatus.SUSPENDED:
                        return True
                return False
            case RegionalDomainSlotStatus.PENDING:
                return next_ == RegionalDomainSlotStatus.SUSPENDED
            case RegionalDomainSlotStatus.ACTIVE:
                return next_ == RegionalDomainSlotStatus.SUSPENDED or next_ == RegionalDomainSlotStatus.CLOSED
            case RegionalDomainSlotStatus.SUSPENDED:
                match next_:
                    case RegionalDomainSlotStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalDomainSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional domain slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_total(self) -> float:
        return round(float(self.retries) - float(self.window_days), 2)

    def copy(self) -> RegionalDomainSlot:
        return RegionalDomainSlot(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            name=self.name,
            column=self.column,
            dataset_id=self.dataset_id,
            retries=self.retries,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_domain_slot(code: str, label: str) -> RegionalDomainSlot:
    """Starts a regional domain slot in status draft."""
    return RegionalDomainSlot(
        code=code,
        label=label,
        window_days=0,
        name="",
        column="",
        dataset_id="",
        retries=0,
        summary="",
        status=RegionalDomainSlotStatus.DRAFT,
    )


class RegionalDomainSlotRule(Protocol):
    """A rule a regional domain slot must pass. Check returns its problems, or none."""

    def check(self, item: RegionalDomainSlot) -> list[str]: ...


@dataclass
class RegionalDomainSlotCodePrefixRule:
    prefix: str

    def check(self, item: RegionalDomainSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalDomainSlotAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: RegionalDomainSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is too long"]
        return []


@dataclass
class RegionalDomainSlotNameLengthRule:
    max_length: int

    def check(self, item: RegionalDomainSlot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalDomainSlotRequiredColumnRule:
    message: str

    def check(self, item: RegionalDomainSlot) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalDomainSlotValidator:
    """Runs every rule of a regional domain slot."""

    rules: list[RegionalDomainSlotRule]

    def validate(self, item: RegionalDomainSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalDomainSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalDomainSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_domain_slot_validator() -> RegionalDomainSlotValidator:
    return RegionalDomainSlotValidator(
        rules=[RegionalDomainSlotCodePrefixRule(prefix="ACM"), RegionalDomainSlotAllowedSummaryRule(allowed=["seasonal", "pending", "legacy"]), RegionalDomainSlotNameLengthRule(max_length=80), RegionalDomainSlotRequiredColumnRule(message="regional domain slot needs an entry")],
    )


class RegionalDomainSlotStore(Protocol):
    """Keeps regional domain slots by code."""

    def find(self, code: str) -> RegionalDomainSlot | None: ...

    def save(self, item: RegionalDomainSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalDomainSlot]: ...


@dataclass
class MemoryRegionalDomainSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalDomainSlot]
    order: list[str]

    def find(self, code: str) -> RegionalDomainSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalDomainSlot) -> None:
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

    def list(self) -> list[RegionalDomainSlot]:
        out: list[RegionalDomainSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_domain_slot_store() -> RegionalDomainSlotStore:
    return MemoryRegionalDomainSlotStore(items={}, order=[])


@dataclass
class CachedRegionalDomainSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalDomainSlotStore
    entries: dict[str, RegionalDomainSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalDomainSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalDomainSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalDomainSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalDomainSlot]:
        return self.inner.list()


def new_cached_regional_domain_slot_store(
    inner: MemoryRegionalDomainSlotStore,
    ttl: int,
    clock: Clock,
) -> RegionalDomainSlotStore:
    return CachedRegionalDomainSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalDomainSlotQuery:
    """Selects regional domain slots. Empty fields match all."""

    label: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalDomainSlot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalDomainSlot]) -> list[RegionalDomainSlot]:
        matched: list[RegionalDomainSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_domain_slots(
    store: RegionalDomainSlotStore,
    query: RegionalDomainSlotQuery,
) -> list[RegionalDomainSlot]:
    return query.apply(store.list())


@dataclass
class RegionalDomainSlotView:
    """How screens and exports show a regional domain slot."""

    code_text: str
    label_text: str
    window_days_text: str
    name: str
    column: str
    dataset_id_text: str
    retries_text: str
    summary: str
    status_label: str


def to_regional_domain_slot_view(item: RegionalDomainSlot) -> RegionalDomainSlotView:
    return RegionalDomainSlotView(
        code_text=item.code,
        label_text=truncate(item.label, 64),
        window_days_text=str(item.window_days),
        name=truncate(item.name, 40),
        column=item.column,
        dataset_id_text=truncate(item.dataset_id, 80),
        retries_text=str(item.retries),
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_regional_domain_slot_views(items: list[RegionalDomainSlot]) -> list[RegionalDomainSlotView]:
    views: list[RegionalDomainSlotView] = []
    for item in items:
        views.append(to_regional_domain_slot_view(item))
    return views


def sum_regional_domain_slot_view(view: RegionalDomainSlotView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_retries = int(view.retries_text)
    return float(parsed_window_days) + float(parsed_retries)


@dataclass
class RegionalDomainSlotReport:
    """Totals of regional domain slots by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_regional_domain_slot_report(
    title: str,
    items: list[RegionalDomainSlot],
    clock: Clock,
) -> RegionalDomainSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return RegionalDomainSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalDomainSlotManager:
    """Moves regional domain slots through their life cycle and keeps a journal of what it did."""

    store: RegionalDomainSlotStore
    validator: RegionalDomainSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional domain slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalDomainSlotStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional domain slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalDomainSlotStatus.CLOSED)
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


def new_regional_domain_slot_manager(store: RegionalDomainSlotStore, clock: Clock) -> RegionalDomainSlotManager:
    return RegionalDomainSlotManager(
        store=store,
        validator=default_regional_domain_slot_validator(),
        clock=clock,
        journal=[],
    )


def regional_domain_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_domain_slot_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_global_tag_policy_budgets_for_slot(items: list[GlobalTagPolicyBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_regional_domain_slots_from_budget(items: list[GlobalTagPolicyBudget]) -> list[RegionalDomainSlot]:
    out: list[RegionalDomainSlot] = []
    for item in items:
        derived = new_regional_domain_slot(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_regional_domain_slot(item: RegionalDomainSlot) -> float:
    return global_tag_policy_budget_weight(8, True)
