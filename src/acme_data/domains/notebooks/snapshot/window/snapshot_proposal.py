"""Snapshot proposals: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SnapshotProposalStatus(StrEnum):
    """Where a snapshot proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SnapshotProposal:
    """The record of a snapshot proposal and its current status."""

    code: str
    title: str
    cost: float
    locale: str
    bytes_scanned: int
    row_count: int
    category: str
    status: SnapshotProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SnapshotProposalStatus) -> bool:
        match self.status:
            case SnapshotProposalStatus.PROPOSED:
                return next_ == SnapshotProposalStatus.APPROVED or next_ == SnapshotProposalStatus.WITHDRAWN
            case SnapshotProposalStatus.APPROVED:
                match next_:
                    case SnapshotProposalStatus.REJECTED | SnapshotProposalStatus.WITHDRAWN:
                        return True
                return False
            case SnapshotProposalStatus.REJECTED:
                return next_ == SnapshotProposalStatus.WITHDRAWN
        return False

    def move_to(self, next_: SnapshotProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_volume(self) -> float:
        return round(float(self.row_count) * self.cost, 2)

    def copy(self) -> SnapshotProposal:
        return SnapshotProposal(
            code=self.code,
            title=self.title,
            cost=self.cost,
            locale=self.locale,
            bytes_scanned=self.bytes_scanned,
            row_count=self.row_count,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_snapshot_proposal(code: str, title: str) -> SnapshotProposal:
    """Starts a snapshot proposal in status proposed."""
    return SnapshotProposal(
        code=code,
        title=title,
        cost=0.0,
        locale="",
        bytes_scanned=0,
        row_count=0,
        category="",
        status=SnapshotProposalStatus.PROPOSED,
    )


class SnapshotProposalRule(Protocol):
    """A rule a snapshot proposal must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotProposal) -> list[str]: ...


@dataclass
class SnapshotProposalRequiredCategoryRule:
    message: str

    def check(self, item: SnapshotProposal) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotProposalAllowedTitleRule:
    allowed: list[str]

    def check(self, item: SnapshotProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is below minimum"]
        return []


@dataclass
class SnapshotProposalLocaleLengthRule:
    max_length: int

    def check(self, item: SnapshotProposal) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotProposalTitleLengthRule:
    max_length: int

    def check(self, item: SnapshotProposal) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotProposalBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotProposal) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class SnapshotProposalValidator:
    """Runs every rule of a snapshot proposal."""

    rules: list[SnapshotProposalRule]

    def validate(self, item: SnapshotProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SnapshotProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_proposal_validator() -> SnapshotProposalValidator:
    return SnapshotProposalValidator(
        rules=[SnapshotProposalRequiredCategoryRule(message="snapshot proposal needs a value"), SnapshotProposalAllowedTitleRule(allowed=["rolling"]), SnapshotProposalLocaleLengthRule(max_length=80), SnapshotProposalTitleLengthRule(max_length=1000), SnapshotProposalBytesScannedRangeRule(min=32, max=3600)],
    )


class SnapshotProposalStore(Protocol):
    """Keeps snapshot proposals by code."""

    def find(self, code: str) -> SnapshotProposal | None: ...

    def save(self, item: SnapshotProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotProposal]: ...


@dataclass
class MemorySnapshotProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotProposal]
    order: list[str]

    def find(self, code: str) -> SnapshotProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotProposal) -> None:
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

    def list(self) -> list[SnapshotProposal]:
        out: list[SnapshotProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_proposal_store() -> SnapshotProposalStore:
    return MemorySnapshotProposalStore(items={}, order=[])


@dataclass
class CachedSnapshotProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotProposalStore
    entries: dict[str, SnapshotProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotProposal]:
        return self.inner.list()


def new_cached_snapshot_proposal_store(
    inner: MemorySnapshotProposalStore,
    ttl: int,
    clock: Clock,
) -> SnapshotProposalStore:
    return CachedSnapshotProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotProposalQuery:
    """Selects snapshot proposals. Empty fields match all."""

    locale: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotProposal) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotProposal]) -> list[SnapshotProposal]:
        matched: list[SnapshotProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_proposals(store: SnapshotProposalStore, query: SnapshotProposalQuery) -> list[SnapshotProposal]:
    return query.apply(store.list())


class SnapshotProposalStep(Protocol):
    """One step of the snapshot proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotProposal, value: float) -> float: ...


@dataclass
class PercentSnapshotProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SnapshotProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSnapshotProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SnapshotProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumSnapshotProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SnapshotProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SnapshotProposalBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: SnapshotProposal, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class FlaggedSnapshotProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SnapshotProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SnapshotProposalEngine:
    """Runs the snapshot proposal steps in order and keeps a trace of each."""

    steps: list[SnapshotProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SnapshotProposal) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SnapshotProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_snapshot_proposal_engine(flags: Registry) -> SnapshotProposalEngine:
    return SnapshotProposalEngine(
        steps=[PercentSnapshotProposalAdjuster(percent=-6.8), CapSnapshotProposalAdjuster(cap=49432.0), MinimumSnapshotProposalAdjuster(minimum=17.7), SnapshotProposalBytesScannedOffsetAdjuster(weight=0.47), FlaggedSnapshotProposalAdjuster(flags=flags, flag="snapshot-proposal-seasonal", percent=3.6)],
        trace=[],
        floor=4.8,
        ceiling=18492.6,
    )


@dataclass
class SnapshotProposalReport:
    """Totals of snapshot proposals by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_snapshot_proposal_report(
    title: str,
    items: list[SnapshotProposal],
    clock: Clock,
) -> SnapshotProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return SnapshotProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SnapshotProposalCoordinator:
    """Moves snapshot proposals through their life cycle and keeps a journal of what it did."""

    store: SnapshotProposalStore
    validator: SnapshotProposalValidator
    clock: Clock
    journal: list[str]
    engine: SnapshotProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(SnapshotProposalStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SnapshotProposalStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot proposal {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_snapshot_proposal_coordinator(
    store: SnapshotProposalStore,
    clock: Clock,
    flags: Registry,
) -> SnapshotProposalCoordinator:
    return SnapshotProposalCoordinator(
        store=store,
        validator=default_snapshot_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_snapshot_proposal_engine(flags),
    )


def classify_snapshot_proposal(score: float) -> str:
    """Names the band a snapshot proposal score falls in."""
    if score < 38.2:
        return "ok"
    if score < 68.5:
        return "minimal"
    if score < 72.7:
        return "medium"
    return "high"


def snapshot_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97582.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97582.0:
            break
        spent += amount
        accepted += 1
    return accepted
