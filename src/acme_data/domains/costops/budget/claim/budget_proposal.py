"""Budget proposals: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.audit.warehouse_credit_baseline import WarehouseCreditBaseline
from acme_data.domains.costops.warehouse_credit.audit.warehouse_credit_review import warehouse_credit_review_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BudgetProposalStatus(StrEnum):
    """Where a budget proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BudgetProposal:
    """A budget proposal. Its code is unique within a tenant."""

    code: str
    title: str
    schema_version: int
    margin: float
    model_id: str
    row_count: int
    visible: bool
    pinned: bool
    active: bool
    quantity: int
    status: BudgetProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BudgetProposalStatus) -> bool:
        match self.status:
            case BudgetProposalStatus.PROPOSED:
                match next_:
                    case BudgetProposalStatus.APPROVED:
                        return True
                return False
            case BudgetProposalStatus.APPROVED:
                match next_:
                    case BudgetProposalStatus.REJECTED:
                        return True
                return False
            case BudgetProposalStatus.REJECTED:
                return next_ == BudgetProposalStatus.WITHDRAWN
        return False

    def move_to(self, next_: BudgetProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'budget proposal'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.row_count) + float(self.schema_version), 2)

    def copy(self) -> BudgetProposal:
        return BudgetProposal(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            margin=self.margin,
            model_id=self.model_id,
            row_count=self.row_count,
            visible=self.visible,
            pinned=self.pinned,
            active=self.active,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_budget_proposal(code: str, title: str) -> BudgetProposal:
    """Starts a budget proposal in status proposed."""
    return BudgetProposal(
        code=code,
        title=title,
        schema_version=0,
        margin=0.0,
        model_id="",
        row_count=0,
        visible=False,
        pinned=False,
        active=False,
        quantity=0,
        status=BudgetProposalStatus.PROPOSED,
    )


class BudgetProposalRule(Protocol):
    """A rule a budget proposal must pass. Check returns its problems, or none."""

    def check(self, item: BudgetProposal) -> list[str]: ...


@dataclass
class BudgetProposalRequiredModelIdRule:
    message: str

    def check(self, item: BudgetProposal) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetProposalAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: BudgetProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is below minimum"]
        return []


@dataclass
class BudgetProposalCodePrefixRule:
    prefix: str

    def check(self, item: BudgetProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BudgetProposalModelIdLengthRule:
    max_length: int

    def check(self, item: BudgetProposal) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetProposalValidator:
    """Runs every rule of a budget proposal."""

    rules: list[BudgetProposalRule]

    def validate(self, item: BudgetProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BudgetProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_proposal_validator() -> BudgetProposalValidator:
    return BudgetProposalValidator(
        rules=[BudgetProposalRequiredModelIdRule(message="budget proposal needs an entry"), BudgetProposalAllowedModelIdRule(allowed=[]), BudgetProposalCodePrefixRule(prefix="OPS"), BudgetProposalModelIdLengthRule(max_length=3600)],
    )


class BudgetProposalStore(Protocol):
    """Keeps budget proposals by code."""

    def find(self, code: str) -> BudgetProposal | None: ...

    def save(self, item: BudgetProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetProposal]: ...


@dataclass
class MemoryBudgetProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetProposal]
    order: list[str]

    def find(self, code: str) -> BudgetProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetProposal) -> None:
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

    def list(self) -> list[BudgetProposal]:
        out: list[BudgetProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_proposal_store() -> BudgetProposalStore:
    return MemoryBudgetProposalStore(items={}, order=[])


@dataclass
class CachedBudgetProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetProposalStore
    entries: dict[str, BudgetProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetProposal]:
        return self.inner.list()


def new_cached_budget_proposal_store(
    inner: MemoryBudgetProposalStore,
    ttl: int,
    clock: Clock,
) -> BudgetProposalStore:
    return CachedBudgetProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetProposalQuery:
    """Selects budget proposals. Empty fields match all."""

    title: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetProposal]) -> list[BudgetProposal]:
        matched: list[BudgetProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_proposals(store: BudgetProposalStore, query: BudgetProposalQuery) -> list[BudgetProposal]:
    return query.apply(store.list())


@dataclass
class BudgetProposalView:
    """How screens and exports show a budget proposal."""

    code_text: str
    title_text: str
    schema_version: str
    margin: str
    model_id: str
    row_count_text: str
    visible_text: str
    pinned_text: str
    active: str
    quantity: str
    status_label: str


def to_budget_proposal_view(item: BudgetProposal) -> BudgetProposalView:
    return BudgetProposalView(
        code_text=truncate(item.code, 64),
        title_text=truncate(item.title, 120),
        schema_version=str(item.schema_version),
        margin=format(item.margin, ".2f"),
        model_id=item.model_id,
        row_count_text=str(item.row_count),
        visible_text=f"{item.visible}",
        pinned_text=f"{item.pinned}",
        active=f"{item.active}",
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_budget_proposal_views(items: list[BudgetProposal]) -> list[BudgetProposalView]:
    views: list[BudgetProposalView] = []
    for item in items:
        views.append(to_budget_proposal_view(item))
    return views


def sum_budget_proposal_view(view: BudgetProposalView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_margin = float(view.margin)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_schema_version) + parsed_margin + float(parsed_row_count)


@dataclass
class BudgetProposalCoordinator:
    """Moves budget proposals through their life cycle and keeps a journal of what it did."""

    store: BudgetProposalStore
    validator: BudgetProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(BudgetProposalStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BudgetProposalStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_budget_proposal_coordinator(store: BudgetProposalStore, clock: Clock) -> BudgetProposalCoordinator:
    return BudgetProposalCoordinator(
        store=store,
        validator=default_budget_proposal_validator(),
        clock=clock,
        journal=[],
    )


def probe_budget_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("budget-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def budget_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72573.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72573.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_warehouse_credit_baselines_for_proposal(items: list[WarehouseCreditBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_budget_proposals_from_baseline(items: list[WarehouseCreditBaseline]) -> list[BudgetProposal]:
    out: list[BudgetProposal] = []
    for item in items:
        derived = new_budget_proposal(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_budget_proposal(item: BudgetProposal) -> str:
    return warehouse_credit_review_bucket(item.adjusted_volume())
