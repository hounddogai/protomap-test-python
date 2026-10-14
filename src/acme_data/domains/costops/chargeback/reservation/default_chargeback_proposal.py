"""Default chargeback proposals: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultChargebackProposalStatus(StrEnum):
    """Where a default chargeback proposal is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultChargebackProposal:
    """A default chargeback proposal. Its code is unique within a tenant."""

    code: str
    label: str
    external_ref: str
    region: str
    starts_at: int
    cost: float
    status: DefaultChargebackProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultChargebackProposalStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultChargebackProposalStatus) -> bool:
        match self.status:
            case DefaultChargebackProposalStatus.PLANNED:
                return next_ == DefaultChargebackProposalStatus.IN_PROGRESS
            case DefaultChargebackProposalStatus.SCHEDULED:
                return next_ == DefaultChargebackProposalStatus.IN_PROGRESS
            case DefaultChargebackProposalStatus.IN_PROGRESS:
                match next_:
                    case DefaultChargebackProposalStatus.COMPLETED:
                        return True
                return False
            case DefaultChargebackProposalStatus.COMPLETED:
                return next_ == DefaultChargebackProposalStatus.CANCELLED
        return False

    def move_to(self, next_: DefaultChargebackProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default chargeback proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'default chargeback proposal'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.starts_at) + self.cost, 2)

    def copy(self) -> DefaultChargebackProposal:
        return DefaultChargebackProposal(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            region=self.region,
            starts_at=self.starts_at,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_chargeback_proposal(code: str, label: str) -> DefaultChargebackProposal:
    """Starts a default chargeback proposal in status planned."""
    return DefaultChargebackProposal(
        code=code,
        label=label,
        external_ref="",
        region="",
        starts_at=0,
        cost=0.0,
        status=DefaultChargebackProposalStatus.PLANNED,
    )


class DefaultChargebackProposalRule(Protocol):
    """A rule a default chargeback proposal must pass. Check returns its problems, or none."""

    def check(self, item: DefaultChargebackProposal) -> list[str]: ...


@dataclass
class DefaultChargebackProposalAllowedLabelRule:
    allowed: list[str]

    def check(self, item: DefaultChargebackProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class DefaultChargebackProposalRequiredLabelRule:
    message: str

    def check(self, item: DefaultChargebackProposal) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultChargebackProposalExternalRefLengthRule:
    max_length: int

    def check(self, item: DefaultChargebackProposal) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultChargebackProposalCodeLengthRule:
    max_length: int

    def check(self, item: DefaultChargebackProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultChargebackProposalCostRangeRule:
    min: float
    max: float

    def check(self, item: DefaultChargebackProposal) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class DefaultChargebackProposalValidator:
    """Runs every rule of a default chargeback proposal."""

    rules: list[DefaultChargebackProposalRule]

    def validate(self, item: DefaultChargebackProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultChargebackProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultChargebackProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_chargeback_proposal_validator() -> DefaultChargebackProposalValidator:
    return DefaultChargebackProposalValidator(
        rules=[DefaultChargebackProposalAllowedLabelRule(allowed=[]), DefaultChargebackProposalRequiredLabelRule(message="default chargeback proposal needs this field"), DefaultChargebackProposalExternalRefLengthRule(max_length=1000), DefaultChargebackProposalCodeLengthRule(max_length=16), DefaultChargebackProposalCostRangeRule(min=0.0, max=2576.4)],
    )


class DefaultChargebackProposalStore(Protocol):
    """Keeps default chargeback proposals by code."""

    def find(self, code: str) -> DefaultChargebackProposal | None: ...

    def save(self, item: DefaultChargebackProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultChargebackProposal]: ...


@dataclass
class MemoryDefaultChargebackProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultChargebackProposal]
    order: list[str]

    def find(self, code: str) -> DefaultChargebackProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultChargebackProposal) -> None:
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

    def list(self) -> list[DefaultChargebackProposal]:
        out: list[DefaultChargebackProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_chargeback_proposal_store() -> DefaultChargebackProposalStore:
    return MemoryDefaultChargebackProposalStore(items={}, order=[])


@dataclass
class CachedDefaultChargebackProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultChargebackProposalStore
    entries: dict[str, DefaultChargebackProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultChargebackProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultChargebackProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultChargebackProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultChargebackProposal]:
        return self.inner.list()


def new_cached_default_chargeback_proposal_store(
    inner: MemoryDefaultChargebackProposalStore,
    ttl: int,
    clock: Clock,
) -> DefaultChargebackProposalStore:
    return CachedDefaultChargebackProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultChargebackProposalQuery:
    """Selects default chargeback proposals. Empty fields match all."""

    region: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultChargebackProposal) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultChargebackProposal]) -> list[DefaultChargebackProposal]:
        matched: list[DefaultChargebackProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_chargeback_proposals(
    store: DefaultChargebackProposalStore,
    query: DefaultChargebackProposalQuery,
) -> list[DefaultChargebackProposal]:
    return query.apply(store.list())


class DefaultChargebackProposalFactor(Protocol):
    """One step of the default chargeback proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultChargebackProposal, value: float) -> float: ...


@dataclass
class RegionDefaultChargebackProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: DefaultChargebackProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDefaultChargebackProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultChargebackProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDefaultChargebackProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultChargebackProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultChargebackProposalEngine:
    """Runs the default chargeback proposal steps in order and keeps a trace of each."""

    steps: list[DefaultChargebackProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultChargebackProposal) -> float:
        current = item.projected_load()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultChargebackProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_chargeback_proposal_engine() -> DefaultChargebackProposalEngine:
    return DefaultChargebackProposalEngine(
        steps=[RegionDefaultChargebackProposalAdjuster(factors={"central": 0.85, "retail": 0.77}), RoundingDefaultChargebackProposalAdjuster(step=0.1), PercentDefaultChargebackProposalAdjuster(percent=-19.2)],
        trace=[],
        floor=4.8,
        ceiling=27671.1,
    )


@dataclass
class DefaultChargebackProposalReport:
    """Totals of default chargeback proposals by region."""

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


def build_default_chargeback_proposal_report(
    title: str,
    items: list[DefaultChargebackProposal],
    clock: Clock,
) -> DefaultChargebackProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return DefaultChargebackProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_default_chargeback_proposal_code(code: str) -> str:
    """Puts a default chargeback proposal code in its canonical DCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCP-"):
        return clean
    return f"DCP-{clean.replace(' ', '-')}"


def merge_default_chargeback_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
