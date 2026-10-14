"""Global budget adjustments: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.schedule.budget_schedule import BudgetSchedule, classify_budget_schedule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalBudgetAdjustmentStatus(StrEnum):
    """Where a global budget adjustment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalBudgetAdjustment:
    """A global budget adjustment. Its code is unique within a tenant."""

    code: str
    title: str
    expires_at: int
    row_count: int
    drift: float
    owner_team: str
    owner_id: str
    weight: float
    visible: bool
    country: str
    status: GlobalBudgetAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalBudgetAdjustmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalBudgetAdjustmentStatus) -> bool:
        match self.status:
            case GlobalBudgetAdjustmentStatus.PROPOSED:
                match next_:
                    case GlobalBudgetAdjustmentStatus.APPROVED | GlobalBudgetAdjustmentStatus.REJECTED:
                        return True
                return False
            case GlobalBudgetAdjustmentStatus.APPROVED:
                return next_ == GlobalBudgetAdjustmentStatus.REJECTED
            case GlobalBudgetAdjustmentStatus.REJECTED:
                match next_:
                    case GlobalBudgetAdjustmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalBudgetAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global budget adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_load(self) -> float:
        return round(float(self.row_count) - float(self.expires_at), 2)

    def copy(self) -> GlobalBudgetAdjustment:
        return GlobalBudgetAdjustment(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            row_count=self.row_count,
            drift=self.drift,
            owner_team=self.owner_team,
            owner_id=self.owner_id,
            weight=self.weight,
            visible=self.visible,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_global_budget_adjustment(code: str, title: str) -> GlobalBudgetAdjustment:
    """Starts a global budget adjustment in status proposed."""
    return GlobalBudgetAdjustment(
        code=code,
        title=title,
        expires_at=0,
        row_count=0,
        drift=0.0,
        owner_team="",
        owner_id="",
        weight=0.0,
        visible=False,
        country="",
        status=GlobalBudgetAdjustmentStatus.PROPOSED,
    )


class GlobalBudgetAdjustmentRule(Protocol):
    """A rule a global budget adjustment must pass. Check returns its problems, or none."""

    def check(self, item: GlobalBudgetAdjustment) -> list[str]: ...


@dataclass
class GlobalBudgetAdjustmentRequiredOwnerIdRule:
    message: str

    def check(self, item: GlobalBudgetAdjustment) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalBudgetAdjustmentRequiredOwnerTeamRule:
    message: str

    def check(self, item: GlobalBudgetAdjustment) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalBudgetAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: GlobalBudgetAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalBudgetAdjustmentRowCountRangeRule:
    min: int
    max: int

    def check(self, item: GlobalBudgetAdjustment) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class GlobalBudgetAdjustmentValidator:
    """Runs every rule of a global budget adjustment."""

    rules: list[GlobalBudgetAdjustmentRule]

    def validate(self, item: GlobalBudgetAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalBudgetAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalBudgetAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_budget_adjustment_validator() -> GlobalBudgetAdjustmentValidator:
    return GlobalBudgetAdjustmentValidator(
        rules=[GlobalBudgetAdjustmentRequiredOwnerIdRule(message="global budget adjustment needs this field"), GlobalBudgetAdjustmentRequiredOwnerTeamRule(message="global budget adjustment needs this field"), GlobalBudgetAdjustmentCodeLengthRule(max_length=32), GlobalBudgetAdjustmentRowCountRangeRule(min=16, max=3600)],
    )


class GlobalBudgetAdjustmentStore(Protocol):
    """Keeps global budget adjustments by code."""

    def find(self, code: str) -> GlobalBudgetAdjustment | None: ...

    def save(self, item: GlobalBudgetAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalBudgetAdjustment]: ...


@dataclass
class MemoryGlobalBudgetAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalBudgetAdjustment]
    order: list[str]

    def find(self, code: str) -> GlobalBudgetAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalBudgetAdjustment) -> None:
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

    def list(self) -> list[GlobalBudgetAdjustment]:
        out: list[GlobalBudgetAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_budget_adjustment_store() -> GlobalBudgetAdjustmentStore:
    return MemoryGlobalBudgetAdjustmentStore(items={}, order=[])


@dataclass
class CachedGlobalBudgetAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalBudgetAdjustmentStore
    entries: dict[str, GlobalBudgetAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalBudgetAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalBudgetAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalBudgetAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalBudgetAdjustment]:
        return self.inner.list()


def new_cached_global_budget_adjustment_store(
    inner: MemoryGlobalBudgetAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> GlobalBudgetAdjustmentStore:
    return CachedGlobalBudgetAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalBudgetAdjustmentQuery:
    """Selects global budget adjustments. Empty fields match all."""

    owner_team: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalBudgetAdjustment) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalBudgetAdjustment]) -> list[GlobalBudgetAdjustment]:
        matched: list[GlobalBudgetAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_budget_adjustments(
    store: GlobalBudgetAdjustmentStore,
    query: GlobalBudgetAdjustmentQuery,
) -> list[GlobalBudgetAdjustment]:
    return query.apply(store.list())


@dataclass
class GlobalBudgetAdjustmentView:
    """How screens and exports show a global budget adjustment."""

    code: str
    title_text: str
    expires_at_text: str
    row_count_text: str
    drift: str
    owner_team: str
    owner_id: str
    weight: str
    visible: str
    country_text: str
    status_label: str


def to_global_budget_adjustment_view(item: GlobalBudgetAdjustment) -> GlobalBudgetAdjustmentView:
    return GlobalBudgetAdjustmentView(
        code=item.code,
        title_text=item.title,
        expires_at_text=str(item.expires_at),
        row_count_text=str(item.row_count),
        drift=format(item.drift, ".2f"),
        owner_team=item.owner_team,
        owner_id=item.owner_id,
        weight=format(item.weight, ".2f"),
        visible=f"{item.visible}",
        country_text=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_global_budget_adjustment_views(items: list[GlobalBudgetAdjustment]) -> list[GlobalBudgetAdjustmentView]:
    views: list[GlobalBudgetAdjustmentView] = []
    for item in items:
        views.append(to_global_budget_adjustment_view(item))
    return views


def sum_global_budget_adjustment_view(view: GlobalBudgetAdjustmentView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_row_count = int(view.row_count_text)
    parsed_drift = float(view.drift)
    return float(parsed_expires_at) + float(parsed_row_count) + parsed_drift


@dataclass
class GlobalBudgetAdjustmentReport:
    """Totals of global budget adjustments by owner team."""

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


def build_global_budget_adjustment_report(
    title: str,
    items: list[GlobalBudgetAdjustment],
    clock: Clock,
) -> GlobalBudgetAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return GlobalBudgetAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalBudgetAdjustmentManager:
    """Moves global budget adjustments through their life cycle and keeps a journal of what it did."""

    store: GlobalBudgetAdjustmentStore
    validator: GlobalBudgetAdjustmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global budget adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalBudgetAdjustmentStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global budget adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalBudgetAdjustmentStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_budget_adjustment_manager(
    store: GlobalBudgetAdjustmentStore,
    clock: Clock,
) -> GlobalBudgetAdjustmentManager:
    return GlobalBudgetAdjustmentManager(
        store=store,
        validator=default_global_budget_adjustment_validator(),
        clock=clock,
        journal=[],
    )


def probe_global_budget_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-budget-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def global_budget_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_budget_schedules_for_adjustment(items: list[BudgetSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_global_budget_adjustments_from_schedule(items: list[BudgetSchedule]) -> list[GlobalBudgetAdjustment]:
    out: list[GlobalBudgetAdjustment] = []
    for item in items:
        derived = new_global_budget_adjustment(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def score_global_budget_adjustment(item: GlobalBudgetAdjustment) -> str:
    return classify_budget_schedule(item.effective_load())
