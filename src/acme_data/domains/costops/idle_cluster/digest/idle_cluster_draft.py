"""Idle cluster drafts: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.cost_claim.primary_query_cost_claim import (
    PrimaryQueryCostClaim,
    normalize_primary_query_cost_claim_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IdleClusterDraftStatus(StrEnum):
    """Where a idle cluster draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class IdleClusterDraft:
    """A idle cluster draft as the idle cluster team keeps it."""

    code: str
    name: str
    ends_at: int
    updated_at: int
    owner_team: str
    status: IdleClusterDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterDraftStatus) -> bool:
        match self.status:
            case IdleClusterDraftStatus.NEW:
                return next_ == IdleClusterDraftStatus.QUEUED or next_ == IdleClusterDraftStatus.DONE
            case IdleClusterDraftStatus.QUEUED:
                match next_:
                    case IdleClusterDraftStatus.FAILED:
                        return True
                return False
            case IdleClusterDraftStatus.RUNNING:
                match next_:
                    case IdleClusterDraftStatus.DONE | IdleClusterDraftStatus.FAILED:
                        return True
                return False
            case IdleClusterDraftStatus.DONE:
                match next_:
                    case IdleClusterDraftStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_volume(self) -> float:
        return round(float(self.updated_at) + float(self.ends_at), 2)

    def copy(self) -> IdleClusterDraft:
        return IdleClusterDraft(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            updated_at=self.updated_at,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_idle_cluster_draft(code: str, name: str) -> IdleClusterDraft:
    """Starts a idle cluster draft in status new."""
    return IdleClusterDraft(
        code=code,
        name=name,
        ends_at=0,
        updated_at=0,
        owner_team="",
        status=IdleClusterDraftStatus.NEW,
    )


class IdleClusterDraftRule(Protocol):
    """A rule a idle cluster draft must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterDraft) -> list[str]: ...


@dataclass
class IdleClusterDraftRequiredOwnerTeamRule:
    message: str

    def check(self, item: IdleClusterDraft) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterDraftEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterDraft) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterDraftUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterDraft) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterDraftValidator:
    """Runs every rule of a idle cluster draft."""

    rules: list[IdleClusterDraftRule]

    def validate(self, item: IdleClusterDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_draft_validator() -> IdleClusterDraftValidator:
    return IdleClusterDraftValidator(
        rules=[IdleClusterDraftRequiredOwnerTeamRule(message="idle cluster draft needs an entry"), IdleClusterDraftEndsAtRangeRule(min=16, max=80), IdleClusterDraftUpdatedAtRangeRule(min=32, max=120)],
    )


class IdleClusterDraftStore(Protocol):
    """Keeps idle cluster drafts by code."""

    def find(self, code: str) -> IdleClusterDraft | None: ...

    def save(self, item: IdleClusterDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterDraft]: ...


@dataclass
class MemoryIdleClusterDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterDraft]
    order: list[str]

    def find(self, code: str) -> IdleClusterDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterDraft) -> None:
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

    def list(self) -> list[IdleClusterDraft]:
        out: list[IdleClusterDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_draft_store() -> IdleClusterDraftStore:
    return MemoryIdleClusterDraftStore(items={}, order=[])


@dataclass
class CachedIdleClusterDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterDraftStore
    entries: dict[str, IdleClusterDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterDraft]:
        return self.inner.list()


def new_cached_idle_cluster_draft_store(
    inner: MemoryIdleClusterDraftStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterDraftStore:
    return CachedIdleClusterDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IdleClusterDraftQuery:
    """Selects idle cluster drafts. Empty fields match all."""

    owner_team: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterDraft) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterDraft]) -> list[IdleClusterDraft]:
        matched: list[IdleClusterDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_drafts(store: IdleClusterDraftStore, query: IdleClusterDraftQuery) -> list[IdleClusterDraft]:
    return query.apply(store.list())


class IdleClusterDraftModifier(Protocol):
    """One step of the idle cluster draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterDraft, value: float) -> float: ...


@dataclass
class CapIdleClusterDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IdleClusterDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class OwnerTeamIdleClusterDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: IdleClusterDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumIdleClusterDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IdleClusterDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class IdleClusterDraftEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: IdleClusterDraft, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class IdleClusterDraftEngine:
    """Runs the idle cluster draft steps in order and keeps a trace of each."""

    steps: list[IdleClusterDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: IdleClusterDraft) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[IdleClusterDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_idle_cluster_draft_engine() -> IdleClusterDraftEngine:
    return IdleClusterDraftEngine(
        steps=[CapIdleClusterDraftAdjuster(cap=24205.0), OwnerTeamIdleClusterDraftAdjuster(factors={"west": 1.39}), MinimumIdleClusterDraftAdjuster(minimum=11.7), IdleClusterDraftEndsAtOffsetAdjuster(weight=0.09)],
        trace=[],
        floor=1.7,
        ceiling=17855.5,
    )


@dataclass
class IdleClusterDraftView:
    """How screens and exports show a idle cluster draft."""

    code_text: str
    name_text: str
    ends_at: str
    updated_at: str
    owner_team: str
    status_label: str


def to_idle_cluster_draft_view(item: IdleClusterDraft) -> IdleClusterDraftView:
    return IdleClusterDraftView(
        code_text=item.code,
        name_text=item.name,
        ends_at=str(item.ends_at),
        updated_at=str(item.updated_at),
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_draft_views(items: list[IdleClusterDraft]) -> list[IdleClusterDraftView]:
    views: list[IdleClusterDraftView] = []
    for item in items:
        views.append(to_idle_cluster_draft_view(item))
    return views


def sum_idle_cluster_draft_view(view: IdleClusterDraftView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_ends_at) + float(parsed_updated_at)


@dataclass
class IdleClusterDraftReport:
    """Totals of idle cluster drafts by owner team."""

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


def build_idle_cluster_draft_report(
    title: str,
    items: list[IdleClusterDraft],
    clock: Clock,
) -> IdleClusterDraftReport:
    groups: dict[str, list[IdleClusterDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IdleClusterDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return IdleClusterDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IdleClusterDraftDesk:
    """Moves idle cluster drafts through their life cycle and keeps a journal of what it did."""

    store: IdleClusterDraftStore
    validator: IdleClusterDraftValidator
    clock: Clock
    journal: list[str]
    engine: IdleClusterDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterDraftStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterDraftStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster draft {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_idle_cluster_draft_desk(store: IdleClusterDraftStore, clock: Clock) -> IdleClusterDraftDesk:
    return IdleClusterDraftDesk(
        store=store,
        validator=default_idle_cluster_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_idle_cluster_draft_engine(),
    )


def idle_cluster_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def idle_cluster_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_idle_cluster_draft_code(code: str) -> str:
    """Puts a idle cluster draft code in its canonical ICD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ICD-"):
        return clean
    return f"ICD-{clean.replace(' ', '-')}"


def idle_cluster_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74817.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74817.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_primary_query_cost_claims_for_draft(items: list[PrimaryQueryCostClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_idle_cluster_drafts_from_claim(items: list[PrimaryQueryCostClaim]) -> list[IdleClusterDraft]:
    out: list[IdleClusterDraft] = []
    for item in items:
        derived = new_idle_cluster_draft(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def reconcile_idle_cluster_draft(item: IdleClusterDraft) -> str:
    return normalize_primary_query_cost_claim_code(item.code)
