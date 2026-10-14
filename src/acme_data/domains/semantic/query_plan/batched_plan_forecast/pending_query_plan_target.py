"""Pending query plan targets: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingQueryPlanTargetStatus(StrEnum):
    """Where a pending query plan target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingQueryPlanTarget:
    """A pending query plan target. Its code is unique within a tenant."""

    code: str
    title: str
    weight: float
    grace_days: int
    owner_team: str
    dataset_id: str
    status: PendingQueryPlanTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingQueryPlanTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingQueryPlanTargetStatus) -> bool:
        match self.status:
            case PendingQueryPlanTargetStatus.PROPOSED:
                return next_ == PendingQueryPlanTargetStatus.APPROVED or next_ == PendingQueryPlanTargetStatus.REJECTED
            case PendingQueryPlanTargetStatus.APPROVED:
                return next_ == PendingQueryPlanTargetStatus.REJECTED
            case PendingQueryPlanTargetStatus.REJECTED:
                match next_:
                    case PendingQueryPlanTargetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PendingQueryPlanTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending query plan target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending query plan target'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.grace_days) + self.weight, 2)

    def copy(self) -> PendingQueryPlanTarget:
        return PendingQueryPlanTarget(
            code=self.code,
            title=self.title,
            weight=self.weight,
            grace_days=self.grace_days,
            owner_team=self.owner_team,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_pending_query_plan_target(code: str, title: str) -> PendingQueryPlanTarget:
    """Starts a pending query plan target in status proposed."""
    return PendingQueryPlanTarget(
        code=code,
        title=title,
        weight=0.0,
        grace_days=0,
        owner_team="",
        dataset_id="",
        status=PendingQueryPlanTargetStatus.PROPOSED,
    )


class PendingQueryPlanTargetRule(Protocol):
    """A rule a pending query plan target must pass. Check returns its problems, or none."""

    def check(self, item: PendingQueryPlanTarget) -> list[str]: ...


@dataclass
class PendingQueryPlanTargetAllowedTitleRule:
    allowed: list[str]

    def check(self, item: PendingQueryPlanTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class PendingQueryPlanTargetRequiredOwnerTeamRule:
    message: str

    def check(self, item: PendingQueryPlanTarget) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQueryPlanTargetRequiredCodeRule:
    message: str

    def check(self, item: PendingQueryPlanTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQueryPlanTargetTitleLengthRule:
    max_length: int

    def check(self, item: PendingQueryPlanTarget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingQueryPlanTargetValidator:
    """Runs every rule of a pending query plan target."""

    rules: list[PendingQueryPlanTargetRule]

    def validate(self, item: PendingQueryPlanTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingQueryPlanTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingQueryPlanTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_query_plan_target_validator() -> PendingQueryPlanTargetValidator:
    return PendingQueryPlanTargetValidator(
        rules=[PendingQueryPlanTargetAllowedTitleRule(allowed=[]), PendingQueryPlanTargetRequiredOwnerTeamRule(message="pending query plan target needs this field"), PendingQueryPlanTargetRequiredCodeRule(message="pending query plan target needs an entry"), PendingQueryPlanTargetTitleLengthRule(max_length=3600)],
    )


class PendingQueryPlanTargetStore(Protocol):
    """Keeps pending query plan targets by code."""

    def find(self, code: str) -> PendingQueryPlanTarget | None: ...

    def save(self, item: PendingQueryPlanTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingQueryPlanTarget]: ...


@dataclass
class MemoryPendingQueryPlanTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingQueryPlanTarget]
    order: list[str]

    def find(self, code: str) -> PendingQueryPlanTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingQueryPlanTarget) -> None:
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

    def list(self) -> list[PendingQueryPlanTarget]:
        out: list[PendingQueryPlanTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_query_plan_target_store() -> PendingQueryPlanTargetStore:
    return MemoryPendingQueryPlanTargetStore(items={}, order=[])


@dataclass
class CachedPendingQueryPlanTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingQueryPlanTargetStore
    entries: dict[str, PendingQueryPlanTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingQueryPlanTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingQueryPlanTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingQueryPlanTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingQueryPlanTarget]:
        return self.inner.list()


def new_cached_pending_query_plan_target_store(
    inner: MemoryPendingQueryPlanTargetStore,
    ttl: int,
    clock: Clock,
) -> PendingQueryPlanTargetStore:
    return CachedPendingQueryPlanTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingQueryPlanTargetQuery:
    """Selects pending query plan targets. Empty fields match all."""

    owner_team: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingQueryPlanTarget) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingQueryPlanTarget]) -> list[PendingQueryPlanTarget]:
        matched: list[PendingQueryPlanTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_query_plan_targets(
    store: PendingQueryPlanTargetStore,
    query: PendingQueryPlanTargetQuery,
) -> list[PendingQueryPlanTarget]:
    return query.apply(store.list())


@dataclass
class PendingQueryPlanTargetView:
    """How screens and exports show a pending query plan target."""

    code_text: str
    title: str
    weight: str
    grace_days: str
    owner_team: str
    dataset_id: str
    status_label: str


def to_pending_query_plan_target_view(item: PendingQueryPlanTarget) -> PendingQueryPlanTargetView:
    return PendingQueryPlanTargetView(
        code_text=item.code,
        title=truncate(item.title, 40),
        weight=format(item.weight, ".2f"),
        grace_days=str(item.grace_days),
        owner_team=item.owner_team,
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_pending_query_plan_target_views(items: list[PendingQueryPlanTarget]) -> list[PendingQueryPlanTargetView]:
    views: list[PendingQueryPlanTargetView] = []
    for item in items:
        views.append(to_pending_query_plan_target_view(item))
    return views


def sum_pending_query_plan_target_view(view: PendingQueryPlanTargetView) -> float:
    parsed_weight = float(view.weight)
    parsed_grace_days = int(view.grace_days)
    return parsed_weight + float(parsed_grace_days)


@dataclass
class PendingQueryPlanTargetReport:
    """Totals of pending query plan targets by owner team."""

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


def build_pending_query_plan_target_report(
    title: str,
    items: list[PendingQueryPlanTarget],
    clock: Clock,
) -> PendingQueryPlanTargetReport:
    groups: dict[str, list[PendingQueryPlanTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingQueryPlanTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return PendingQueryPlanTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingQueryPlanTargetDesk:
    """Moves pending query plan targets through their life cycle and keeps a journal of what it did."""

    store: PendingQueryPlanTargetStore
    validator: PendingQueryPlanTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query plan target {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingQueryPlanTargetStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query plan target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingQueryPlanTargetStatus.WITHDRAWN)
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


def new_pending_query_plan_target_desk(
    store: PendingQueryPlanTargetStore,
    clock: Clock,
) -> PendingQueryPlanTargetDesk:
    return PendingQueryPlanTargetDesk(
        store=store,
        validator=default_pending_query_plan_target_validator(),
        clock=clock,
        journal=[],
    )


def pending_query_plan_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31442.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31442.0:
            break
        spent += amount
        accepted += 1
    return accepted


def pending_query_plan_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
