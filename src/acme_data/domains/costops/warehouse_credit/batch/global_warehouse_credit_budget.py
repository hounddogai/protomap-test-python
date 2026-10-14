"""Global warehouse credit budgets: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlobalWarehouseCreditBudgetStatus(StrEnum):
    """Where a global warehouse credit budget is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalWarehouseCreditBudget:
    """The record of a global warehouse credit budget and its current status."""

    code: str
    name: str
    source: str
    bytes_scanned: int
    revision: int
    ceiling: float
    ratio: float
    dataset_id: str
    margin: float
    weight: float
    status: GlobalWarehouseCreditBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalWarehouseCreditBudgetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalWarehouseCreditBudgetStatus) -> bool:
        match self.status:
            case GlobalWarehouseCreditBudgetStatus.REQUESTED:
                match next_:
                    case GlobalWarehouseCreditBudgetStatus.EXPIRED:
                        return True
                return False
            case GlobalWarehouseCreditBudgetStatus.GRANTED:
                match next_:
                    case GlobalWarehouseCreditBudgetStatus.REVOKED:
                        return True
                return False
            case GlobalWarehouseCreditBudgetStatus.REVOKED:
                return next_ == GlobalWarehouseCreditBudgetStatus.EXPIRED
        return False

    def move_to(self, next_: GlobalWarehouseCreditBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global warehouse credit budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_value(self) -> float:
        return round(self.weight + float(self.revision), 2)

    def copy(self) -> GlobalWarehouseCreditBudget:
        return GlobalWarehouseCreditBudget(
            code=self.code,
            name=self.name,
            source=self.source,
            bytes_scanned=self.bytes_scanned,
            revision=self.revision,
            ceiling=self.ceiling,
            ratio=self.ratio,
            dataset_id=self.dataset_id,
            margin=self.margin,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_global_warehouse_credit_budget(code: str, name: str) -> GlobalWarehouseCreditBudget:
    """Starts a global warehouse credit budget in status requested."""
    return GlobalWarehouseCreditBudget(
        code=code,
        name=name,
        source="",
        bytes_scanned=0,
        revision=0,
        ceiling=0.0,
        ratio=0.0,
        dataset_id="",
        margin=0.0,
        weight=0.0,
        status=GlobalWarehouseCreditBudgetStatus.REQUESTED,
    )


class GlobalWarehouseCreditBudgetRule(Protocol):
    """A rule a global warehouse credit budget must pass. Check returns its problems, or none."""

    def check(self, item: GlobalWarehouseCreditBudget) -> list[str]: ...


@dataclass
class GlobalWarehouseCreditBudgetAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: GlobalWarehouseCreditBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is unknown"]
        return []


@dataclass
class GlobalWarehouseCreditBudgetSourceLengthRule:
    max_length: int

    def check(self, item: GlobalWarehouseCreditBudget) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalWarehouseCreditBudgetCodeLengthRule:
    max_length: int

    def check(self, item: GlobalWarehouseCreditBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalWarehouseCreditBudgetCeilingRangeRule:
    min: float
    max: float

    def check(self, item: GlobalWarehouseCreditBudget) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class GlobalWarehouseCreditBudgetValidator:
    """Runs every rule of a global warehouse credit budget."""

    rules: list[GlobalWarehouseCreditBudgetRule]

    def validate(self, item: GlobalWarehouseCreditBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalWarehouseCreditBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalWarehouseCreditBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_warehouse_credit_budget_validator() -> GlobalWarehouseCreditBudgetValidator:
    return GlobalWarehouseCreditBudgetValidator(
        rules=[GlobalWarehouseCreditBudgetAllowedDatasetIdRule(allowed=["adaptive", "tiered"]), GlobalWarehouseCreditBudgetSourceLengthRule(max_length=64), GlobalWarehouseCreditBudgetCodeLengthRule(max_length=120), GlobalWarehouseCreditBudgetCeilingRangeRule(min=5.1, max=266.1)],
    )


class GlobalWarehouseCreditBudgetStore(Protocol):
    """Keeps global warehouse credit budgets by code."""

    def find(self, code: str) -> GlobalWarehouseCreditBudget | None: ...

    def save(self, item: GlobalWarehouseCreditBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalWarehouseCreditBudget]: ...


@dataclass
class MemoryGlobalWarehouseCreditBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalWarehouseCreditBudget]
    order: list[str]

    def find(self, code: str) -> GlobalWarehouseCreditBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalWarehouseCreditBudget) -> None:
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

    def list(self) -> list[GlobalWarehouseCreditBudget]:
        out: list[GlobalWarehouseCreditBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_warehouse_credit_budget_store() -> GlobalWarehouseCreditBudgetStore:
    return MemoryGlobalWarehouseCreditBudgetStore(items={}, order=[])


@dataclass
class CachedGlobalWarehouseCreditBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalWarehouseCreditBudgetStore
    entries: dict[str, GlobalWarehouseCreditBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalWarehouseCreditBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalWarehouseCreditBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalWarehouseCreditBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalWarehouseCreditBudget]:
        return self.inner.list()


def new_cached_global_warehouse_credit_budget_store(
    inner: MemoryGlobalWarehouseCreditBudgetStore,
    ttl: int,
    clock: Clock,
) -> GlobalWarehouseCreditBudgetStore:
    return CachedGlobalWarehouseCreditBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalWarehouseCreditBudgetQuery:
    """Selects global warehouse credit budgets. Empty fields match all."""

    source: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalWarehouseCreditBudget) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalWarehouseCreditBudget]) -> list[GlobalWarehouseCreditBudget]:
        matched: list[GlobalWarehouseCreditBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_warehouse_credit_budgets(
    store: GlobalWarehouseCreditBudgetStore,
    query: GlobalWarehouseCreditBudgetQuery,
) -> list[GlobalWarehouseCreditBudget]:
    return query.apply(store.list())


@dataclass
class GlobalWarehouseCreditBudgetService:
    """Moves global warehouse credit budgets through their life cycle and keeps a journal of what it did."""

    store: GlobalWarehouseCreditBudgetStore
    validator: GlobalWarehouseCreditBudgetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global warehouse credit budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalWarehouseCreditBudgetStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global warehouse credit budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalWarehouseCreditBudgetStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_global_warehouse_credit_budget_service(
    store: GlobalWarehouseCreditBudgetStore,
    clock: Clock,
) -> GlobalWarehouseCreditBudgetService:
    return GlobalWarehouseCreditBudgetService(
        store=store,
        validator=default_global_warehouse_credit_budget_validator(),
        clock=clock,
        journal=[],
    )


def global_warehouse_credit_budget_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_global_warehouse_credit_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-warehouse-credit-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def global_warehouse_credit_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7279.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7279.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_global_warehouse_credit_budget_code(code: str) -> str:
    """Puts a global warehouse credit budget code in its canonical GWCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GWCB-"):
        return clean
    return f"GWCB-{clean.replace(' ', '-')}"
