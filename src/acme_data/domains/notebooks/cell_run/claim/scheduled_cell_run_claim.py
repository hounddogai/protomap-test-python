"""Scheduled cell run claims: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.claim.default_schedule_ledger import DefaultScheduleLedger
from acme_data.domains.notebooks.schedule.claim.manual_schedule_claim import normalize_manual_schedule_claim_code
from acme_data.domains.notebooks.snapshot.claim.snapshot_claim import normalize_snapshot_claim_code
from acme_data.domains.notebooks.snapshot.claim.snapshot_request import SnapshotRequest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledCellRunClaimStatus(StrEnum):
    """Where a scheduled cell run claim is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledCellRunClaim:
    """A scheduled cell run claim as the cell run team keeps it."""

    code: str
    label: str
    accuracy: float
    row_count: int
    rate: float
    quantity: int
    pinned: bool
    maximum: float
    status: ScheduledCellRunClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCellRunClaimStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCellRunClaimStatus) -> bool:
        match self.status:
            case ScheduledCellRunClaimStatus.REQUESTED:
                return next_ == ScheduledCellRunClaimStatus.EXPIRED
            case ScheduledCellRunClaimStatus.GRANTED:
                return next_ == ScheduledCellRunClaimStatus.REVOKED
            case ScheduledCellRunClaimStatus.REVOKED:
                match next_:
                    case ScheduledCellRunClaimStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledCellRunClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled cell run claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'scheduled cell run claim'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.quantity) + self.accuracy, 2)

    def copy(self) -> ScheduledCellRunClaim:
        return ScheduledCellRunClaim(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            row_count=self.row_count,
            rate=self.rate,
            quantity=self.quantity,
            pinned=self.pinned,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_cell_run_claim(code: str, label: str) -> ScheduledCellRunClaim:
    """Starts a scheduled cell run claim in status requested."""
    return ScheduledCellRunClaim(
        code=code,
        label=label,
        accuracy=0.0,
        row_count=0,
        rate=0.0,
        quantity=0,
        pinned=False,
        maximum=0.0,
        status=ScheduledCellRunClaimStatus.REQUESTED,
    )


class ScheduledCellRunClaimRule(Protocol):
    """A rule a scheduled cell run claim must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCellRunClaim) -> list[str]: ...


@dataclass
class ScheduledCellRunClaimCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledCellRunClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCellRunClaimRequiredCodeRule:
    message: str

    def check(self, item: ScheduledCellRunClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCellRunClaimRequiredLabelRule:
    message: str

    def check(self, item: ScheduledCellRunClaim) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCellRunClaimRateRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledCellRunClaim) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class ScheduledCellRunClaimAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledCellRunClaim) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class ScheduledCellRunClaimValidator:
    """Runs every rule of a scheduled cell run claim."""

    rules: list[ScheduledCellRunClaimRule]

    def validate(self, item: ScheduledCellRunClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledCellRunClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCellRunClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_cell_run_claim_validator() -> ScheduledCellRunClaimValidator:
    return ScheduledCellRunClaimValidator(
        rules=[ScheduledCellRunClaimCodeLengthRule(max_length=255), ScheduledCellRunClaimRequiredCodeRule(message="scheduled cell run claim needs a value"), ScheduledCellRunClaimRequiredLabelRule(message="scheduled cell run claim needs a value"), ScheduledCellRunClaimRateRangeRule(min=0.1, max=405.1), ScheduledCellRunClaimAccuracyRangeRule(min=4.5, max=562.4)],
    )


class ScheduledCellRunClaimStore(Protocol):
    """Keeps scheduled cell run claims by code."""

    def find(self, code: str) -> ScheduledCellRunClaim | None: ...

    def save(self, item: ScheduledCellRunClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCellRunClaim]: ...


@dataclass
class MemoryScheduledCellRunClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCellRunClaim]
    order: list[str]

    def find(self, code: str) -> ScheduledCellRunClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCellRunClaim) -> None:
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

    def list(self) -> list[ScheduledCellRunClaim]:
        out: list[ScheduledCellRunClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_cell_run_claim_store() -> ScheduledCellRunClaimStore:
    return MemoryScheduledCellRunClaimStore(items={}, order=[])


@dataclass
class CachedScheduledCellRunClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCellRunClaimStore
    entries: dict[str, ScheduledCellRunClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCellRunClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCellRunClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCellRunClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCellRunClaim]:
        return self.inner.list()


def new_cached_scheduled_cell_run_claim_store(
    inner: MemoryScheduledCellRunClaimStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCellRunClaimStore:
    return CachedScheduledCellRunClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCellRunClaimQuery:
    """Selects scheduled cell run claims. Empty fields match all."""

    label: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCellRunClaim) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCellRunClaim]) -> list[ScheduledCellRunClaim]:
        matched: list[ScheduledCellRunClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_cell_run_claims(
    store: ScheduledCellRunClaimStore,
    query: ScheduledCellRunClaimQuery,
) -> list[ScheduledCellRunClaim]:
    return query.apply(store.list())


@dataclass
class ScheduledCellRunClaimReport:
    """Totals of scheduled cell run claims by label."""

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


def build_scheduled_cell_run_claim_report(
    title: str,
    items: list[ScheduledCellRunClaim],
    clock: Clock,
) -> ScheduledCellRunClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledCellRunClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledCellRunClaimService:
    """Moves scheduled cell run claims through their life cycle and keeps a journal of what it did."""

    store: ScheduledCellRunClaimStore
    validator: ScheduledCellRunClaimValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled cell run claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledCellRunClaimStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled cell run claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledCellRunClaimStatus.EXPIRED)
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


def new_scheduled_cell_run_claim_service(
    store: ScheduledCellRunClaimStore,
    clock: Clock,
) -> ScheduledCellRunClaimService:
    return ScheduledCellRunClaimService(
        store=store,
        validator=default_scheduled_cell_run_claim_validator(),
        clock=clock,
        journal=[],
    )


def merge_scheduled_cell_run_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_cell_run_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_scheduled_cell_run_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-cell-run-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_scheduled_cell_run_claim_code(code: str) -> str:
    """Puts a scheduled cell run claim code in its canonical SCRC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCRC-"):
        return clean
    return f"SCRC-{clean.replace(' ', '-')}"


def summarize_snapshot_requests_for_claim(items: list[SnapshotRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_scheduled_cell_run_claims_from_request(items: list[SnapshotRequest]) -> list[ScheduledCellRunClaim]:
    out: list[ScheduledCellRunClaim] = []
    for item in items:
        derived = new_scheduled_cell_run_claim(item.code + "-draft", item.label())
        out.append(derived)
    return out


def compute_scheduled_cell_run_claim(item: ScheduledCellRunClaim) -> str:
    return normalize_snapshot_claim_code(item.code)


def summarize_default_schedule_ledgers_for_claim(items: list[DefaultScheduleLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_scheduled_cell_run_claims_from_ledger(items: list[DefaultScheduleLedger]) -> list[ScheduledCellRunClaim]:
    out: list[ScheduledCellRunClaim] = []
    for item in items:
        derived = new_scheduled_cell_run_claim(item.code + "-draft", item.label())
        out.append(derived)
    return out


def compute_scheduled_cell_run_claim_extra(item: ScheduledCellRunClaim) -> str:
    return normalize_manual_schedule_claim_code(item.code)
