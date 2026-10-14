"""Adaptive rollback drafts: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveRollbackDraftStatus(StrEnum):
    """Where a adaptive rollback draft is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveRollbackDraft:
    """A adaptive rollback draft. Its code is unique within a tenant."""

    code: str
    name: str
    amount: float
    active: bool
    watermark: int
    owner_id: str
    quantity: int
    status: AdaptiveRollbackDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveRollbackDraftStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveRollbackDraftStatus) -> bool:
        match self.status:
            case AdaptiveRollbackDraftStatus.IDLE:
                match next_:
                    case AdaptiveRollbackDraftStatus.READY | AdaptiveRollbackDraftStatus.STOPPED:
                        return True
                return False
            case AdaptiveRollbackDraftStatus.WARMING:
                match next_:
                    case AdaptiveRollbackDraftStatus.READY | AdaptiveRollbackDraftStatus.STOPPED:
                        return True
                return False
            case AdaptiveRollbackDraftStatus.READY:
                match next_:
                    case AdaptiveRollbackDraftStatus.DRAINING | AdaptiveRollbackDraftStatus.STOPPED:
                        return True
                return False
            case AdaptiveRollbackDraftStatus.DRAINING:
                match next_:
                    case AdaptiveRollbackDraftStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveRollbackDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive rollback draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_load(self) -> float:
        return round(float(self.quantity) * self.amount, 2)

    def copy(self) -> AdaptiveRollbackDraft:
        return AdaptiveRollbackDraft(
            code=self.code,
            name=self.name,
            amount=self.amount,
            active=self.active,
            watermark=self.watermark,
            owner_id=self.owner_id,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_rollback_draft(code: str, name: str) -> AdaptiveRollbackDraft:
    """Starts a adaptive rollback draft in status idle."""
    return AdaptiveRollbackDraft(
        code=code,
        name=name,
        amount=0.0,
        active=False,
        watermark=0,
        owner_id="",
        quantity=0,
        status=AdaptiveRollbackDraftStatus.IDLE,
    )


class AdaptiveRollbackDraftRule(Protocol):
    """A rule a adaptive rollback draft must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveRollbackDraft) -> list[str]: ...


@dataclass
class AdaptiveRollbackDraftRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveRollbackDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveRollbackDraftWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveRollbackDraft) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveRollbackDraftQuantityRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveRollbackDraft) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveRollbackDraftOwnerIdLengthRule:
    max_length: int

    def check(self, item: AdaptiveRollbackDraft) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveRollbackDraftActiveGuardRule:
    limit: float

    def check(self, item: AdaptiveRollbackDraft) -> list[str]:
        if item.active and item.amount > self.limit:
            return [f"amount {item.amount} exceeds {self.limit} while active"]
        return []


@dataclass
class AdaptiveRollbackDraftNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveRollbackDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveRollbackDraftValidator:
    """Runs every rule of a adaptive rollback draft."""

    rules: list[AdaptiveRollbackDraftRule]

    def validate(self, item: AdaptiveRollbackDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveRollbackDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveRollbackDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_rollback_draft_validator() -> AdaptiveRollbackDraftValidator:
    return AdaptiveRollbackDraftValidator(
        rules=[AdaptiveRollbackDraftRequiredCodeRule(message="adaptive rollback draft needs this field"), AdaptiveRollbackDraftWatermarkRangeRule(min=32, max=3600), AdaptiveRollbackDraftQuantityRangeRule(min=16, max=64), AdaptiveRollbackDraftOwnerIdLengthRule(max_length=255), AdaptiveRollbackDraftActiveGuardRule(limit=7.2), AdaptiveRollbackDraftNameLengthRule(max_length=3600)],
    )


class AdaptiveRollbackDraftStore(Protocol):
    """Keeps adaptive rollback drafts by code."""

    def find(self, code: str) -> AdaptiveRollbackDraft | None: ...

    def save(self, item: AdaptiveRollbackDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveRollbackDraft]: ...


@dataclass
class MemoryAdaptiveRollbackDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveRollbackDraft]
    order: list[str]

    def find(self, code: str) -> AdaptiveRollbackDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveRollbackDraft) -> None:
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

    def list(self) -> list[AdaptiveRollbackDraft]:
        out: list[AdaptiveRollbackDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_rollback_draft_store() -> AdaptiveRollbackDraftStore:
    return MemoryAdaptiveRollbackDraftStore(items={}, order=[])


@dataclass
class CachedAdaptiveRollbackDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveRollbackDraftStore
    entries: dict[str, AdaptiveRollbackDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveRollbackDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveRollbackDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveRollbackDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveRollbackDraft]:
        return self.inner.list()


def new_cached_adaptive_rollback_draft_store(
    inner: MemoryAdaptiveRollbackDraftStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveRollbackDraftStore:
    return CachedAdaptiveRollbackDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveRollbackDraftQuery:
    """Selects adaptive rollback drafts. Empty fields match all."""

    name: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveRollbackDraft) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveRollbackDraft]) -> list[AdaptiveRollbackDraft]:
        matched: list[AdaptiveRollbackDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_rollback_drafts(
    store: AdaptiveRollbackDraftStore,
    query: AdaptiveRollbackDraftQuery,
) -> list[AdaptiveRollbackDraft]:
    return query.apply(store.list())


@dataclass
class AdaptiveRollbackDraftView:
    """How screens and exports show a adaptive rollback draft."""

    code: str
    name: str
    amount: str
    active_text: str
    watermark: str
    owner_id: str
    quantity: str
    status_label: str


def to_adaptive_rollback_draft_view(item: AdaptiveRollbackDraft) -> AdaptiveRollbackDraftView:
    return AdaptiveRollbackDraftView(
        code=truncate(item.code, 80),
        name=item.name,
        amount=format(item.amount, ".2f"),
        active_text=f"{item.active}",
        watermark=str(item.watermark),
        owner_id=item.owner_id,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_rollback_draft_views(items: list[AdaptiveRollbackDraft]) -> list[AdaptiveRollbackDraftView]:
    views: list[AdaptiveRollbackDraftView] = []
    for item in items:
        views.append(to_adaptive_rollback_draft_view(item))
    return views


def sum_adaptive_rollback_draft_view(view: AdaptiveRollbackDraftView) -> float:
    parsed_amount = float(view.amount)
    parsed_watermark = int(view.watermark)
    parsed_quantity = int(view.quantity)
    return parsed_amount + float(parsed_watermark) + float(parsed_quantity)


@dataclass
class AdaptiveRollbackDraftReport:
    """Totals of adaptive rollback drafts by name."""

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


def build_adaptive_rollback_draft_report(
    title: str,
    items: list[AdaptiveRollbackDraft],
    clock: Clock,
) -> AdaptiveRollbackDraftReport:
    groups: dict[str, list[AdaptiveRollbackDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveRollbackDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return AdaptiveRollbackDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveRollbackDraftService:
    """Moves adaptive rollback drafts through their life cycle and keeps a journal of what it did."""

    store: AdaptiveRollbackDraftStore
    validator: AdaptiveRollbackDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive rollback draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveRollbackDraftStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive rollback draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveRollbackDraftStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_adaptive_rollback_draft_service(
    store: AdaptiveRollbackDraftStore,
    clock: Clock,
) -> AdaptiveRollbackDraftService:
    return AdaptiveRollbackDraftService(
        store=store,
        validator=default_adaptive_rollback_draft_validator(),
        clock=clock,
        journal=[],
    )


def merge_adaptive_rollback_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_rollback_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def adaptive_rollback_draft_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
