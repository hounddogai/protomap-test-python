"""Cell run adjustments: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.estimate.notebook_entry import notebook_entry_weight
from acme_data.domains.notebooks.notebook.estimate.notebook_policy import NotebookPolicy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CellRunAdjustmentStatus(StrEnum):
    """Where a cell run adjustment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CellRunAdjustment:
    """A cell run adjustment. Its code is unique within a tenant."""

    code: str
    label: str
    currency: str
    batch_size: int
    discount: float
    status: CellRunAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunAdjustmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CellRunAdjustmentStatus) -> bool:
        match self.status:
            case CellRunAdjustmentStatus.PROPOSED:
                return next_ == CellRunAdjustmentStatus.WITHDRAWN
            case CellRunAdjustmentStatus.APPROVED:
                return next_ == CellRunAdjustmentStatus.WITHDRAWN
            case CellRunAdjustmentStatus.REJECTED:
                return next_ == CellRunAdjustmentStatus.WITHDRAWN
        return False

    def move_to(self, next_: CellRunAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_load(self) -> float:
        return round(self.discount * float(self.batch_size), 2)

    def copy(self) -> CellRunAdjustment:
        return CellRunAdjustment(
            code=self.code,
            label=self.label,
            currency=self.currency,
            batch_size=self.batch_size,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_cell_run_adjustment(code: str, label: str) -> CellRunAdjustment:
    """Starts a cell run adjustment in status proposed."""
    return CellRunAdjustment(
        code=code,
        label=label,
        currency="",
        batch_size=0,
        discount=0.0,
        status=CellRunAdjustmentStatus.PROPOSED,
    )


class CellRunAdjustmentRule(Protocol):
    """A rule a cell run adjustment must pass. Check returns its problems, or none."""

    def check(self, item: CellRunAdjustment) -> list[str]: ...


@dataclass
class CellRunAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: CellRunAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunAdjustmentCurrencyLengthRule:
    max_length: int

    def check(self, item: CellRunAdjustment) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunAdjustmentAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: CellRunAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is below minimum"]
        return []


@dataclass
class CellRunAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: CellRunAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CellRunAdjustmentRequiredCurrencyRule:
    message: str

    def check(self, item: CellRunAdjustment) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: CellRunAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunAdjustmentValidator:
    """Runs every rule of a cell run adjustment."""

    rules: list[CellRunAdjustmentRule]

    def validate(self, item: CellRunAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CellRunAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_adjustment_validator() -> CellRunAdjustmentValidator:
    return CellRunAdjustmentValidator(
        rules=[CellRunAdjustmentRequiredCodeRule(message="cell run adjustment needs this field"), CellRunAdjustmentCurrencyLengthRule(max_length=120), CellRunAdjustmentAllowedCurrencyRule(allowed=[]), CellRunAdjustmentCodePrefixRule(prefix="OPS"), CellRunAdjustmentRequiredCurrencyRule(message="cell run adjustment needs this field"), CellRunAdjustmentCodeLengthRule(max_length=1000)],
    )


class CellRunAdjustmentStore(Protocol):
    """Keeps cell run adjustments by code."""

    def find(self, code: str) -> CellRunAdjustment | None: ...

    def save(self, item: CellRunAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunAdjustment]: ...


@dataclass
class MemoryCellRunAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunAdjustment]
    order: list[str]

    def find(self, code: str) -> CellRunAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunAdjustment) -> None:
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

    def list(self) -> list[CellRunAdjustment]:
        out: list[CellRunAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_adjustment_store() -> CellRunAdjustmentStore:
    return MemoryCellRunAdjustmentStore(items={}, order=[])


@dataclass
class CachedCellRunAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunAdjustmentStore
    entries: dict[str, CellRunAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunAdjustment]:
        return self.inner.list()


def new_cached_cell_run_adjustment_store(
    inner: MemoryCellRunAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> CellRunAdjustmentStore:
    return CachedCellRunAdjustmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunAdjustmentQuery:
    """Selects cell run adjustments. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunAdjustment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunAdjustment]) -> list[CellRunAdjustment]:
        matched: list[CellRunAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_adjustments(
    store: CellRunAdjustmentStore,
    query: CellRunAdjustmentQuery,
) -> list[CellRunAdjustment]:
    return query.apply(store.list())


@dataclass
class CellRunAdjustmentView:
    """How screens and exports show a cell run adjustment."""

    code_text: str
    label_text: str
    currency: str
    batch_size: str
    discount: str
    status_label: str


def to_cell_run_adjustment_view(item: CellRunAdjustment) -> CellRunAdjustmentView:
    return CellRunAdjustmentView(
        code_text=truncate(item.code, 120),
        label_text=item.label,
        currency=item.currency,
        batch_size=str(item.batch_size),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_adjustment_views(items: list[CellRunAdjustment]) -> list[CellRunAdjustmentView]:
    views: list[CellRunAdjustmentView] = []
    for item in items:
        views.append(to_cell_run_adjustment_view(item))
    return views


def sum_cell_run_adjustment_view(view: CellRunAdjustmentView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_discount = float(view.discount)
    return float(parsed_batch_size) + parsed_discount


@dataclass
class CellRunAdjustmentReport:
    """Totals of cell run adjustments by label."""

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


def build_cell_run_adjustment_report(
    title: str,
    items: list[CellRunAdjustment],
    clock: Clock,
) -> CellRunAdjustmentReport:
    groups: dict[str, list[CellRunAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CellRunAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return CellRunAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CellRunAdjustmentService:
    """Moves cell run adjustments through their life cycle and keeps a journal of what it did."""

    store: CellRunAdjustmentStore
    validator: CellRunAdjustmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunAdjustmentStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunAdjustmentStatus.WITHDRAWN)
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


def new_cell_run_adjustment_service(store: CellRunAdjustmentStore, clock: Clock) -> CellRunAdjustmentService:
    return CellRunAdjustmentService(
        store=store,
        validator=default_cell_run_adjustment_validator(),
        clock=clock,
        journal=[],
    )


def cell_run_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67619.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67619.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_cell_run_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_cell_run_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_notebook_policies_for_adjustment(items: list[NotebookPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_cell_run_adjustments_from_policy(items: list[NotebookPolicy]) -> list[CellRunAdjustment]:
    out: list[CellRunAdjustment] = []
    for item in items:
        derived = new_cell_run_adjustment(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def assign_cell_run_adjustment(item: CellRunAdjustment) -> float:
    return notebook_entry_weight(9, True)
