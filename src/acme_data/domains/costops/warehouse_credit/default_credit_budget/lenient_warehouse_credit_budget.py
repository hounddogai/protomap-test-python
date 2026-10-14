"""Lenient warehouse credit budgets: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.proposal.pending_idle_cluster_rule import (
    PendingIdleClusterRule,
    pending_idle_cluster_rule_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientWarehouseCreditBudgetStatus(StrEnum):
    """Where a lenient warehouse credit budget is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientWarehouseCreditBudget:
    """A lenient warehouse credit budget. Its code is unique within a tenant."""

    code: str
    title: str
    label: str
    drift: float
    notes: str
    owner_id: str
    owner_team: str
    version: int
    dataset_id: str
    floor_value: float
    duration_minutes: int
    status: LenientWarehouseCreditBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientWarehouseCreditBudgetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientWarehouseCreditBudgetStatus) -> bool:
        match self.status:
            case LenientWarehouseCreditBudgetStatus.OPEN:
                match next_:
                    case LenientWarehouseCreditBudgetStatus.RESOLVED:
                        return True
                return False
            case LenientWarehouseCreditBudgetStatus.IN_REVIEW:
                return next_ == LenientWarehouseCreditBudgetStatus.REOPENED
            case LenientWarehouseCreditBudgetStatus.RESOLVED:
                return next_ == LenientWarehouseCreditBudgetStatus.REOPENED or next_ == LenientWarehouseCreditBudgetStatus.ARCHIVED
            case LenientWarehouseCreditBudgetStatus.REOPENED:
                match next_:
                    case LenientWarehouseCreditBudgetStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientWarehouseCreditBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient warehouse credit budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'lenient warehouse credit budget'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.duration_minutes) - self.floor_value, 2)

    def copy(self) -> LenientWarehouseCreditBudget:
        return LenientWarehouseCreditBudget(
            code=self.code,
            title=self.title,
            label=self.label,
            drift=self.drift,
            notes=self.notes,
            owner_id=self.owner_id,
            owner_team=self.owner_team,
            version=self.version,
            dataset_id=self.dataset_id,
            floor_value=self.floor_value,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_lenient_warehouse_credit_budget(code: str, title: str) -> LenientWarehouseCreditBudget:
    """Starts a lenient warehouse credit budget in status open."""
    return LenientWarehouseCreditBudget(
        code=code,
        title=title,
        label="",
        drift=0.0,
        notes="",
        owner_id="",
        owner_team="",
        version=0,
        dataset_id="",
        floor_value=0.0,
        duration_minutes=0,
        status=LenientWarehouseCreditBudgetStatus.OPEN,
    )


class LenientWarehouseCreditBudgetRule(Protocol):
    """A rule a lenient warehouse credit budget must pass. Check returns its problems, or none."""

    def check(self, item: LenientWarehouseCreditBudget) -> list[str]: ...


@dataclass
class LenientWarehouseCreditBudgetCodePrefixRule:
    prefix: str

    def check(self, item: LenientWarehouseCreditBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientWarehouseCreditBudgetFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: LenientWarehouseCreditBudget) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientWarehouseCreditBudgetDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: LenientWarehouseCreditBudget) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientWarehouseCreditBudgetDriftRangeRule:
    min: float
    max: float

    def check(self, item: LenientWarehouseCreditBudget) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class LenientWarehouseCreditBudgetValidator:
    """Runs every rule of a lenient warehouse credit budget."""

    rules: list[LenientWarehouseCreditBudgetRule]

    def validate(self, item: LenientWarehouseCreditBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientWarehouseCreditBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientWarehouseCreditBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_warehouse_credit_budget_validator() -> LenientWarehouseCreditBudgetValidator:
    return LenientWarehouseCreditBudgetValidator(
        rules=[LenientWarehouseCreditBudgetCodePrefixRule(prefix="OPS"), LenientWarehouseCreditBudgetFloorValueRangeRule(min=3.1, max=843.9), LenientWarehouseCreditBudgetDurationMinutesRangeRule(min=3600, max=3600), LenientWarehouseCreditBudgetDriftRangeRule(min=3.2, max=92.3)],
    )


class LenientWarehouseCreditBudgetStore(Protocol):
    """Keeps lenient warehouse credit budgets by code."""

    def find(self, code: str) -> LenientWarehouseCreditBudget | None: ...

    def save(self, item: LenientWarehouseCreditBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientWarehouseCreditBudget]: ...


@dataclass
class MemoryLenientWarehouseCreditBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientWarehouseCreditBudget]
    order: list[str]

    def find(self, code: str) -> LenientWarehouseCreditBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientWarehouseCreditBudget) -> None:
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

    def list(self) -> list[LenientWarehouseCreditBudget]:
        out: list[LenientWarehouseCreditBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_warehouse_credit_budget_store() -> LenientWarehouseCreditBudgetStore:
    return MemoryLenientWarehouseCreditBudgetStore(items={}, order=[])


@dataclass
class CachedLenientWarehouseCreditBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientWarehouseCreditBudgetStore
    entries: dict[str, LenientWarehouseCreditBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientWarehouseCreditBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientWarehouseCreditBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientWarehouseCreditBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientWarehouseCreditBudget]:
        return self.inner.list()


def new_cached_lenient_warehouse_credit_budget_store(
    inner: MemoryLenientWarehouseCreditBudgetStore,
    ttl: int,
    clock: Clock,
) -> LenientWarehouseCreditBudgetStore:
    return CachedLenientWarehouseCreditBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientWarehouseCreditBudgetQuery:
    """Selects lenient warehouse credit budgets. Empty fields match all."""

    owner_team: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientWarehouseCreditBudget) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientWarehouseCreditBudget]) -> list[LenientWarehouseCreditBudget]:
        matched: list[LenientWarehouseCreditBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_warehouse_credit_budgets(
    store: LenientWarehouseCreditBudgetStore,
    query: LenientWarehouseCreditBudgetQuery,
) -> list[LenientWarehouseCreditBudget]:
    return query.apply(store.list())


class LenientWarehouseCreditBudgetStep(Protocol):
    """One step of the lenient warehouse credit budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientWarehouseCreditBudget, value: float) -> float: ...


@dataclass
class LenientWarehouseCreditBudgetDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: LenientWarehouseCreditBudget, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class FlaggedLenientWarehouseCreditBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientWarehouseCreditBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentLenientWarehouseCreditBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientWarehouseCreditBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamLenientWarehouseCreditBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: LenientWarehouseCreditBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapLenientWarehouseCreditBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientWarehouseCreditBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientWarehouseCreditBudgetEngine:
    """Runs the lenient warehouse credit budget steps in order and keeps a trace of each."""

    steps: list[LenientWarehouseCreditBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientWarehouseCreditBudget) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientWarehouseCreditBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_warehouse_credit_budget_engine(flags: Registry) -> LenientWarehouseCreditBudgetEngine:
    return LenientWarehouseCreditBudgetEngine(
        steps=[LenientWarehouseCreditBudgetDurationMinutesOffsetAdjuster(weight=0.34), FlaggedLenientWarehouseCreditBudgetAdjuster(flags=flags, flag="lenient-warehouse-credit-budget-primary", percent=-4.7), PercentLenientWarehouseCreditBudgetAdjuster(percent=-15.1), OwnerTeamLenientWarehouseCreditBudgetAdjuster(factors={"west": 1.09, "online": 0.84}), CapLenientWarehouseCreditBudgetAdjuster(cap=39529.0)],
        trace=[],
        floor=1.2,
        ceiling=26691.4,
    )


@dataclass
class LenientWarehouseCreditBudgetView:
    """How screens and exports show a lenient warehouse credit budget."""

    code: str
    title: str
    label_text: str
    drift: str
    notes_text: str
    owner_id_text: str
    owner_team: str
    version: str
    dataset_id: str
    floor_value: str
    duration_minutes: str
    status_label: str


def to_lenient_warehouse_credit_budget_view(item: LenientWarehouseCreditBudget) -> LenientWarehouseCreditBudgetView:
    return LenientWarehouseCreditBudgetView(
        code=item.code,
        title=item.title,
        label_text=item.label,
        drift=format(item.drift, ".2f"),
        notes_text=truncate(item.notes, 64),
        owner_id_text=truncate(item.owner_id, 120),
        owner_team=truncate(item.owner_team, 80),
        version=str(item.version),
        dataset_id=item.dataset_id,
        floor_value=format(item.floor_value, ".2f"),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_warehouse_credit_budget_views(
    items: list[LenientWarehouseCreditBudget],
) -> list[LenientWarehouseCreditBudgetView]:
    views: list[LenientWarehouseCreditBudgetView] = []
    for item in items:
        views.append(to_lenient_warehouse_credit_budget_view(item))
    return views


def sum_lenient_warehouse_credit_budget_view(view: LenientWarehouseCreditBudgetView) -> float:
    parsed_drift = float(view.drift)
    parsed_version = int(view.version)
    parsed_floor_value = float(view.floor_value)
    return parsed_drift + float(parsed_version) + parsed_floor_value


@dataclass
class LenientWarehouseCreditBudgetReport:
    """Totals of lenient warehouse credit budgets by owner team."""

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


def build_lenient_warehouse_credit_budget_report(
    title: str,
    items: list[LenientWarehouseCreditBudget],
    clock: Clock,
) -> LenientWarehouseCreditBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return LenientWarehouseCreditBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientWarehouseCreditBudgetWorkflow:
    """Moves lenient warehouse credit budgets through their life cycle and keeps a journal of what it did."""

    store: LenientWarehouseCreditBudgetStore
    validator: LenientWarehouseCreditBudgetValidator
    clock: Clock
    journal: list[str]
    engine: LenientWarehouseCreditBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient warehouse credit budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientWarehouseCreditBudgetStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient warehouse credit budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientWarehouseCreditBudgetStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient warehouse credit budget {code} not found")
        result = self.engine.run(item)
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


def new_lenient_warehouse_credit_budget_workflow(
    store: LenientWarehouseCreditBudgetStore,
    clock: Clock,
    flags: Registry,
) -> LenientWarehouseCreditBudgetWorkflow:
    return LenientWarehouseCreditBudgetWorkflow(
        store=store,
        validator=default_lenient_warehouse_credit_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_warehouse_credit_budget_engine(flags),
    )


def merge_lenient_warehouse_credit_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_lenient_warehouse_credit_budget_code(code: str) -> str:
    """Puts a lenient warehouse credit budget code in its canonical LWCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LWCB-"):
        return clean
    return f"LWCB-{clean.replace(' ', '-')}"


def lenient_warehouse_credit_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11386.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11386.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_lenient_warehouse_credit_budget(score: float) -> str:
    """Names the band a lenient warehouse credit budget score falls in."""
    if score < 73.5:
        return "watch"
    if score < 76.7:
        return "ok"
    return "medium"


def summarize_pending_idle_cluster_rules_for_budget(items: list[PendingIdleClusterRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_lenient_warehouse_credit_budgets_from_rule(
    items: list[PendingIdleClusterRule],
) -> list[LenientWarehouseCreditBudget]:
    out: list[LenientWarehouseCreditBudget] = []
    for item in items:
        derived = new_lenient_warehouse_credit_budget(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def balance_lenient_warehouse_credit_budget(item: LenientWarehouseCreditBudget) -> float:
    return pending_idle_cluster_rule_weight(2, True)
