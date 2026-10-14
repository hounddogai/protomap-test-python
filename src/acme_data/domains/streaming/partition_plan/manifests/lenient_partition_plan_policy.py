"""Lenient partition plan policies: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientPartitionPlanPolicyStatus(StrEnum):
    """Where a lenient partition plan policy is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientPartitionPlanPolicy:
    """A lenient partition plan policy as the partition plan team keeps it."""

    code: str
    name: str
    active: bool
    external_ref: str
    checksum: str
    pinned: bool
    discount: float
    job_id: str
    approved: bool
    limit: int
    segment: str
    status: LenientPartitionPlanPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientPartitionPlanPolicyStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientPartitionPlanPolicyStatus) -> bool:
        match self.status:
            case LenientPartitionPlanPolicyStatus.IDLE:
                match next_:
                    case LenientPartitionPlanPolicyStatus.DRAINING:
                        return True
                return False
            case LenientPartitionPlanPolicyStatus.WARMING:
                return next_ == LenientPartitionPlanPolicyStatus.STOPPED
            case LenientPartitionPlanPolicyStatus.READY:
                return next_ == LenientPartitionPlanPolicyStatus.DRAINING
            case LenientPartitionPlanPolicyStatus.DRAINING:
                match next_:
                    case LenientPartitionPlanPolicyStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientPartitionPlanPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient partition plan policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_load(self) -> float:
        return round(float(self.limit) + self.discount, 2)

    def copy(self) -> LenientPartitionPlanPolicy:
        return LenientPartitionPlanPolicy(
            code=self.code,
            name=self.name,
            active=self.active,
            external_ref=self.external_ref,
            checksum=self.checksum,
            pinned=self.pinned,
            discount=self.discount,
            job_id=self.job_id,
            approved=self.approved,
            limit=self.limit,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_lenient_partition_plan_policy(code: str, name: str) -> LenientPartitionPlanPolicy:
    """Starts a lenient partition plan policy in status idle."""
    return LenientPartitionPlanPolicy(
        code=code,
        name=name,
        active=False,
        external_ref="",
        checksum="",
        pinned=False,
        discount=0.0,
        job_id="",
        approved=False,
        limit=0,
        segment="",
        status=LenientPartitionPlanPolicyStatus.IDLE,
    )


class LenientPartitionPlanPolicyRule(Protocol):
    """A rule a lenient partition plan policy must pass. Check returns its problems, or none."""

    def check(self, item: LenientPartitionPlanPolicy) -> list[str]: ...


@dataclass
class LenientPartitionPlanPolicyDiscountRangeRule:
    min: float
    max: float

    def check(self, item: LenientPartitionPlanPolicy) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class LenientPartitionPlanPolicyNameLengthRule:
    max_length: int

    def check(self, item: LenientPartitionPlanPolicy) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientPartitionPlanPolicyLimitRangeRule:
    min: int
    max: int

    def check(self, item: LenientPartitionPlanPolicy) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientPartitionPlanPolicyCodeLengthRule:
    max_length: int

    def check(self, item: LenientPartitionPlanPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientPartitionPlanPolicyRequiredChecksumRule:
    message: str

    def check(self, item: LenientPartitionPlanPolicy) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientPartitionPlanPolicyExternalRefLengthRule:
    max_length: int

    def check(self, item: LenientPartitionPlanPolicy) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientPartitionPlanPolicyValidator:
    """Runs every rule of a lenient partition plan policy."""

    rules: list[LenientPartitionPlanPolicyRule]

    def validate(self, item: LenientPartitionPlanPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientPartitionPlanPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientPartitionPlanPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_partition_plan_policy_validator() -> LenientPartitionPlanPolicyValidator:
    return LenientPartitionPlanPolicyValidator(
        rules=[LenientPartitionPlanPolicyDiscountRangeRule(min=2.2, max=3467.9), LenientPartitionPlanPolicyNameLengthRule(max_length=80), LenientPartitionPlanPolicyLimitRangeRule(min=255, max=3600), LenientPartitionPlanPolicyCodeLengthRule(max_length=3600), LenientPartitionPlanPolicyRequiredChecksumRule(message="lenient partition plan policy needs this field"), LenientPartitionPlanPolicyExternalRefLengthRule(max_length=16)],
    )


class LenientPartitionPlanPolicyStore(Protocol):
    """Keeps lenient partition plan policies by code."""

    def find(self, code: str) -> LenientPartitionPlanPolicy | None: ...

    def save(self, item: LenientPartitionPlanPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientPartitionPlanPolicy]: ...


@dataclass
class MemoryLenientPartitionPlanPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientPartitionPlanPolicy]
    order: list[str]

    def find(self, code: str) -> LenientPartitionPlanPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientPartitionPlanPolicy) -> None:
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

    def list(self) -> list[LenientPartitionPlanPolicy]:
        out: list[LenientPartitionPlanPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_partition_plan_policy_store() -> LenientPartitionPlanPolicyStore:
    return MemoryLenientPartitionPlanPolicyStore(items={}, order=[])


@dataclass
class CachedLenientPartitionPlanPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientPartitionPlanPolicyStore
    entries: dict[str, LenientPartitionPlanPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientPartitionPlanPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientPartitionPlanPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientPartitionPlanPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientPartitionPlanPolicy]:
        return self.inner.list()


def new_cached_lenient_partition_plan_policy_store(
    inner: MemoryLenientPartitionPlanPolicyStore,
    ttl: int,
    clock: Clock,
) -> LenientPartitionPlanPolicyStore:
    return CachedLenientPartitionPlanPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientPartitionPlanPolicyQuery:
    """Selects lenient partition plan policies. Empty fields match all."""

    segment: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientPartitionPlanPolicy) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientPartitionPlanPolicy]) -> list[LenientPartitionPlanPolicy]:
        matched: list[LenientPartitionPlanPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_partition_plan_policies(
    store: LenientPartitionPlanPolicyStore,
    query: LenientPartitionPlanPolicyQuery,
) -> list[LenientPartitionPlanPolicy]:
    return query.apply(store.list())


@dataclass
class LenientPartitionPlanPolicyView:
    """How screens and exports show a lenient partition plan policy."""

    code: str
    name_text: str
    active: str
    external_ref: str
    checksum: str
    pinned_text: str
    discount: str
    job_id: str
    approved: str
    limit: str
    segment: str
    status_label: str


def to_lenient_partition_plan_policy_view(item: LenientPartitionPlanPolicy) -> LenientPartitionPlanPolicyView:
    return LenientPartitionPlanPolicyView(
        code=truncate(item.code, 64),
        name_text=item.name,
        active=f"{item.active}",
        external_ref=item.external_ref,
        checksum=truncate(item.checksum, 120),
        pinned_text=f"{item.pinned}",
        discount=format(item.discount, ".2f"),
        job_id=item.job_id,
        approved=f"{item.approved}",
        limit=str(item.limit),
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_partition_plan_policy_views(
    items: list[LenientPartitionPlanPolicy],
) -> list[LenientPartitionPlanPolicyView]:
    views: list[LenientPartitionPlanPolicyView] = []
    for item in items:
        views.append(to_lenient_partition_plan_policy_view(item))
    return views


def sum_lenient_partition_plan_policy_view(view: LenientPartitionPlanPolicyView) -> float:
    parsed_discount = float(view.discount)
    parsed_limit = int(view.limit)
    return parsed_discount + float(parsed_limit)


@dataclass
class LenientPartitionPlanPolicyReport:
    """Totals of lenient partition plan policies by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_lenient_partition_plan_policy_report(
    title: str,
    items: list[LenientPartitionPlanPolicy],
    clock: Clock,
) -> LenientPartitionPlanPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientPartitionPlanPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientPartitionPlanPolicyCoordinator:
    """Moves lenient partition plan policies through their life cycle and keeps a journal of what it did."""

    store: LenientPartitionPlanPolicyStore
    validator: LenientPartitionPlanPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient partition plan policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientPartitionPlanPolicyStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient partition plan policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientPartitionPlanPolicyStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_lenient_partition_plan_policy_coordinator(
    store: LenientPartitionPlanPolicyStore,
    clock: Clock,
) -> LenientPartitionPlanPolicyCoordinator:
    return LenientPartitionPlanPolicyCoordinator(
        store=store,
        validator=default_lenient_partition_plan_policy_validator(),
        clock=clock,
        journal=[],
    )


def normalize_lenient_partition_plan_policy_code(code: str) -> str:
    """Puts a lenient partition plan policy code in its canonical LPPP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LPPP-"):
        return clean
    return f"LPPP-{clean.replace(' ', '-')}"


def lenient_partition_plan_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6877.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6877.0:
            break
        spent += amount
        accepted += 1
    return accepted
