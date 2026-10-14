"""Capped sync run milestones: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedSyncRunMilestoneStatus(StrEnum):
    """Where a capped sync run milestone is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedSyncRunMilestone:
    """One capped sync run milestone, with what the planners need to act on it."""

    code: str
    title: str
    owner_team: str
    retries: int
    revision: int
    status: CappedSyncRunMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedSyncRunMilestoneStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedSyncRunMilestoneStatus) -> bool:
        match self.status:
            case CappedSyncRunMilestoneStatus.OPEN:
                match next_:
                    case CappedSyncRunMilestoneStatus.REOPENED:
                        return True
                return False
            case CappedSyncRunMilestoneStatus.IN_REVIEW:
                match next_:
                    case CappedSyncRunMilestoneStatus.RESOLVED | CappedSyncRunMilestoneStatus.ARCHIVED:
                        return True
                return False
            case CappedSyncRunMilestoneStatus.RESOLVED:
                match next_:
                    case CappedSyncRunMilestoneStatus.REOPENED | CappedSyncRunMilestoneStatus.ARCHIVED:
                        return True
                return False
            case CappedSyncRunMilestoneStatus.REOPENED:
                return next_ == CappedSyncRunMilestoneStatus.ARCHIVED
        return False

    def move_to(self, next_: CappedSyncRunMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped sync run milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'capped sync run milestone'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.revision) + float(self.retries), 2)

    def copy(self) -> CappedSyncRunMilestone:
        return CappedSyncRunMilestone(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            retries=self.retries,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_capped_sync_run_milestone(code: str, title: str) -> CappedSyncRunMilestone:
    """Starts a capped sync run milestone in status open."""
    return CappedSyncRunMilestone(
        code=code,
        title=title,
        owner_team="",
        retries=0,
        revision=0,
        status=CappedSyncRunMilestoneStatus.OPEN,
    )


class CappedSyncRunMilestoneRule(Protocol):
    """A rule a capped sync run milestone must pass. Check returns its problems, or none."""

    def check(self, item: CappedSyncRunMilestone) -> list[str]: ...


@dataclass
class CappedSyncRunMilestoneRequiredOwnerTeamRule:
    message: str

    def check(self, item: CappedSyncRunMilestone) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedSyncRunMilestoneAllowedTitleRule:
    allowed: list[str]

    def check(self, item: CappedSyncRunMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is inconsistent"]
        return []


@dataclass
class CappedSyncRunMilestoneOwnerTeamLengthRule:
    max_length: int

    def check(self, item: CappedSyncRunMilestone) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedSyncRunMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: CappedSyncRunMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedSyncRunMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: CappedSyncRunMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedSyncRunMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: CappedSyncRunMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedSyncRunMilestoneValidator:
    """Runs every rule of a capped sync run milestone."""

    rules: list[CappedSyncRunMilestoneRule]

    def validate(self, item: CappedSyncRunMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedSyncRunMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedSyncRunMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_sync_run_milestone_validator() -> CappedSyncRunMilestoneValidator:
    return CappedSyncRunMilestoneValidator(
        rules=[CappedSyncRunMilestoneRequiredOwnerTeamRule(message="capped sync run milestone needs an entry"), CappedSyncRunMilestoneAllowedTitleRule(allowed=["legacy", "rolling"]), CappedSyncRunMilestoneOwnerTeamLengthRule(max_length=64), CappedSyncRunMilestoneTitleLengthRule(max_length=64), CappedSyncRunMilestoneCodeLengthRule(max_length=86400), CappedSyncRunMilestoneCodePrefixRule(prefix="OPS")],
    )


class CappedSyncRunMilestoneStore(Protocol):
    """Keeps capped sync run milestones by code."""

    def find(self, code: str) -> CappedSyncRunMilestone | None: ...

    def save(self, item: CappedSyncRunMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedSyncRunMilestone]: ...


@dataclass
class MemoryCappedSyncRunMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedSyncRunMilestone]
    order: list[str]

    def find(self, code: str) -> CappedSyncRunMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedSyncRunMilestone) -> None:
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

    def list(self) -> list[CappedSyncRunMilestone]:
        out: list[CappedSyncRunMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_sync_run_milestone_store() -> CappedSyncRunMilestoneStore:
    return MemoryCappedSyncRunMilestoneStore(items={}, order=[])


@dataclass
class CachedCappedSyncRunMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedSyncRunMilestoneStore
    entries: dict[str, CappedSyncRunMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedSyncRunMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedSyncRunMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedSyncRunMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedSyncRunMilestone]:
        return self.inner.list()


def new_cached_capped_sync_run_milestone_store(
    inner: MemoryCappedSyncRunMilestoneStore,
    ttl: int,
    clock: Clock,
) -> CappedSyncRunMilestoneStore:
    return CachedCappedSyncRunMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedSyncRunMilestoneQuery:
    """Selects capped sync run milestones. Empty fields match all."""

    owner_team: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedSyncRunMilestone) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedSyncRunMilestone]) -> list[CappedSyncRunMilestone]:
        matched: list[CappedSyncRunMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_sync_run_milestones(
    store: CappedSyncRunMilestoneStore,
    query: CappedSyncRunMilestoneQuery,
) -> list[CappedSyncRunMilestone]:
    return query.apply(store.list())


class CappedSyncRunMilestoneStep(Protocol):
    """One step of the capped sync run milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedSyncRunMilestone, value: float) -> float: ...


@dataclass
class CappedSyncRunMilestoneRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: CappedSyncRunMilestone, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class OwnerTeamCappedSyncRunMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: CappedSyncRunMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCappedSyncRunMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedSyncRunMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedSyncRunMilestoneEngine:
    """Runs the capped sync run milestone steps in order and keeps a trace of each."""

    steps: list[CappedSyncRunMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedSyncRunMilestone) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedSyncRunMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_sync_run_milestone_engine() -> CappedSyncRunMilestoneEngine:
    return CappedSyncRunMilestoneEngine(
        steps=[CappedSyncRunMilestoneRetriesOffsetAdjuster(weight=0.73), OwnerTeamCappedSyncRunMilestoneAdjuster(factors={"south": 0.83, "online": 1.0}), TieredCappedSyncRunMilestoneAdjuster(bounds=[628.0, 2736.0, 7811.0, 8321.0], rates=[0.94, 0.94, 0.96, 0.83])],
        trace=[],
        floor=4.6,
        ceiling=44292.6,
    )


@dataclass
class CappedSyncRunMilestoneReport:
    """Totals of capped sync run milestones by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_capped_sync_run_milestone_report(
    title: str,
    items: list[CappedSyncRunMilestone],
    clock: Clock,
) -> CappedSyncRunMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return CappedSyncRunMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedSyncRunMilestoneWorkflow:
    """Moves capped sync run milestones through their life cycle and keeps a journal of what it did."""

    store: CappedSyncRunMilestoneStore
    validator: CappedSyncRunMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: CappedSyncRunMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped sync run milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedSyncRunMilestoneStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped sync run milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedSyncRunMilestoneStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped sync run milestone {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_capped_sync_run_milestone_workflow(
    store: CappedSyncRunMilestoneStore,
    clock: Clock,
) -> CappedSyncRunMilestoneWorkflow:
    return CappedSyncRunMilestoneWorkflow(
        store=store,
        validator=default_capped_sync_run_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_sync_run_milestone_engine(),
    )


def normalize_capped_sync_run_milestone_code(code: str) -> str:
    """Puts a capped sync run milestone code in its canonical CSRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CSRM-"):
        return clean
    return f"CSRM-{clean.replace(' ', '-')}"


def capped_sync_run_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67925.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67925.0:
            break
        spent += amount
        accepted += 1
    return accepted
