"""Manual certification allocations: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualCertificationAllocationStatus(StrEnum):
    """Where a manual certification allocation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualCertificationAllocation:
    """A manual certification allocation. Its code is unique within a tenant."""

    code: str
    label: str
    feature_name: str
    score: float
    pinned: bool
    grace_days: int
    active: bool
    freshness_hours: int
    approved: bool
    budget: float
    visible: bool
    status: ManualCertificationAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualCertificationAllocationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualCertificationAllocationStatus) -> bool:
        match self.status:
            case ManualCertificationAllocationStatus.REQUESTED:
                return next_ == ManualCertificationAllocationStatus.GRANTED or next_ == ManualCertificationAllocationStatus.REVOKED
            case ManualCertificationAllocationStatus.GRANTED:
                return next_ == ManualCertificationAllocationStatus.REVOKED
            case ManualCertificationAllocationStatus.REVOKED:
                return next_ == ManualCertificationAllocationStatus.EXPIRED
        return False

    def move_to(self, next_: ManualCertificationAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual certification allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'manual certification allocation'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.grace_days) * float(self.freshness_hours), 2)

    def copy(self) -> ManualCertificationAllocation:
        return ManualCertificationAllocation(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            score=self.score,
            pinned=self.pinned,
            grace_days=self.grace_days,
            active=self.active,
            freshness_hours=self.freshness_hours,
            approved=self.approved,
            budget=self.budget,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_certification_allocation(code: str, label: str) -> ManualCertificationAllocation:
    """Starts a manual certification allocation in status requested."""
    return ManualCertificationAllocation(
        code=code,
        label=label,
        feature_name="",
        score=0.0,
        pinned=False,
        grace_days=0,
        active=False,
        freshness_hours=0,
        approved=False,
        budget=0.0,
        visible=False,
        status=ManualCertificationAllocationStatus.REQUESTED,
    )


class ManualCertificationAllocationRule(Protocol):
    """A rule a manual certification allocation must pass. Check returns its problems, or none."""

    def check(self, item: ManualCertificationAllocation) -> list[str]: ...


@dataclass
class ManualCertificationAllocationGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ManualCertificationAllocation) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class ManualCertificationAllocationAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: ManualCertificationAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is stale"]
        return []


@dataclass
class ManualCertificationAllocationRequiredCodeRule:
    message: str

    def check(self, item: ManualCertificationAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualCertificationAllocationCodePrefixRule:
    prefix: str

    def check(self, item: ManualCertificationAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualCertificationAllocationValidator:
    """Runs every rule of a manual certification allocation."""

    rules: list[ManualCertificationAllocationRule]

    def validate(self, item: ManualCertificationAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualCertificationAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualCertificationAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_certification_allocation_validator() -> ManualCertificationAllocationValidator:
    return ManualCertificationAllocationValidator(
        rules=[ManualCertificationAllocationGraceDaysRangeRule(min=80, max=86400), ManualCertificationAllocationAllowedFeatureNameRule(allowed=["legacy"]), ManualCertificationAllocationRequiredCodeRule(message="manual certification allocation needs this field"), ManualCertificationAllocationCodePrefixRule(prefix="Q")],
    )


class ManualCertificationAllocationStore(Protocol):
    """Keeps manual certification allocations by code."""

    def find(self, code: str) -> ManualCertificationAllocation | None: ...

    def save(self, item: ManualCertificationAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualCertificationAllocation]: ...


@dataclass
class MemoryManualCertificationAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualCertificationAllocation]
    order: list[str]

    def find(self, code: str) -> ManualCertificationAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualCertificationAllocation) -> None:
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

    def list(self) -> list[ManualCertificationAllocation]:
        out: list[ManualCertificationAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_certification_allocation_store() -> ManualCertificationAllocationStore:
    return MemoryManualCertificationAllocationStore(items={}, order=[])


@dataclass
class CachedManualCertificationAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualCertificationAllocationStore
    entries: dict[str, ManualCertificationAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualCertificationAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualCertificationAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualCertificationAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualCertificationAllocation]:
        return self.inner.list()


def new_cached_manual_certification_allocation_store(
    inner: MemoryManualCertificationAllocationStore,
    ttl: int,
    clock: Clock,
) -> ManualCertificationAllocationStore:
    return CachedManualCertificationAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualCertificationAllocationQuery:
    """Selects manual certification allocations. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualCertificationAllocation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualCertificationAllocation]) -> list[ManualCertificationAllocation]:
        matched: list[ManualCertificationAllocation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_certification_allocations(
    store: ManualCertificationAllocationStore,
    query: ManualCertificationAllocationQuery,
) -> list[ManualCertificationAllocation]:
    return query.apply(store.list())


@dataclass
class ManualCertificationAllocationReport:
    """Totals of manual certification allocations by label."""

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


def build_manual_certification_allocation_report(
    title: str,
    items: list[ManualCertificationAllocation],
    clock: Clock,
) -> ManualCertificationAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return ManualCertificationAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualCertificationAllocationCoordinator:
    """Moves manual certification allocations through their life cycle and keeps a journal of what it did."""

    store: ManualCertificationAllocationStore
    validator: ManualCertificationAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual certification allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualCertificationAllocationStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual certification allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualCertificationAllocationStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_manual_certification_allocation_coordinator(
    store: ManualCertificationAllocationStore,
    clock: Clock,
) -> ManualCertificationAllocationCoordinator:
    return ManualCertificationAllocationCoordinator(
        store=store,
        validator=default_manual_certification_allocation_validator(),
        clock=clock,
        journal=[],
    )


def probe_manual_certification_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-certification-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_certification_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64566.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64566.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_manual_certification_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_certification_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
