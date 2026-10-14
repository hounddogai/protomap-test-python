"""Rolling variant plans: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.analysis_threshold.analysis_review import classify_analysis_review
from acme_data.domains.experimentation.analysis.analysis_threshold.analysis_score import AnalysisScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingVariantPlanStatus(StrEnum):
    """Where a rolling variant plan is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingVariantPlan:
    """One rolling variant plan, with what the planners need to act on it."""

    code: str
    label: str
    notes: str
    margin: float
    region: str
    approved: bool
    schema_version: int
    freshness_hours: int
    status: RollingVariantPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingVariantPlanStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingVariantPlanStatus) -> bool:
        match self.status:
            case RollingVariantPlanStatus.PLANNED:
                match next_:
                    case RollingVariantPlanStatus.SCHEDULED:
                        return True
                return False
            case RollingVariantPlanStatus.SCHEDULED:
                return next_ == RollingVariantPlanStatus.COMPLETED or next_ == RollingVariantPlanStatus.CANCELLED
            case RollingVariantPlanStatus.IN_PROGRESS:
                match next_:
                    case RollingVariantPlanStatus.COMPLETED | RollingVariantPlanStatus.CANCELLED:
                        return True
                return False
            case RollingVariantPlanStatus.COMPLETED:
                match next_:
                    case RollingVariantPlanStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingVariantPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling variant plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_exposure(self) -> float:
        return round(self.margin + float(self.schema_version), 2)

    def copy(self) -> RollingVariantPlan:
        return RollingVariantPlan(
            code=self.code,
            label=self.label,
            notes=self.notes,
            margin=self.margin,
            region=self.region,
            approved=self.approved,
            schema_version=self.schema_version,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_rolling_variant_plan(code: str, label: str) -> RollingVariantPlan:
    """Starts a rolling variant plan in status planned."""
    return RollingVariantPlan(
        code=code,
        label=label,
        notes="",
        margin=0.0,
        region="",
        approved=False,
        schema_version=0,
        freshness_hours=0,
        status=RollingVariantPlanStatus.PLANNED,
    )


class RollingVariantPlanRule(Protocol):
    """A rule a rolling variant plan must pass. Check returns its problems, or none."""

    def check(self, item: RollingVariantPlan) -> list[str]: ...


@dataclass
class RollingVariantPlanRequiredLabelRule:
    message: str

    def check(self, item: RollingVariantPlan) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingVariantPlanAllowedNotesRule:
    allowed: list[str]

    def check(self, item: RollingVariantPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is below minimum"]
        return []


@dataclass
class RollingVariantPlanCodeLengthRule:
    max_length: int

    def check(self, item: RollingVariantPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingVariantPlanApprovedGuardRule:
    limit: float

    def check(self, item: RollingVariantPlan) -> list[str]:
        if item.approved and item.margin > self.limit:
            return [f"margin {item.margin} exceeds {self.limit} while approved"]
        return []


@dataclass
class RollingVariantPlanValidator:
    """Runs every rule of a rolling variant plan."""

    rules: list[RollingVariantPlanRule]

    def validate(self, item: RollingVariantPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingVariantPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingVariantPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_variant_plan_validator() -> RollingVariantPlanValidator:
    return RollingVariantPlanValidator(
        rules=[RollingVariantPlanRequiredLabelRule(message="rolling variant plan needs a value"), RollingVariantPlanAllowedNotesRule(allowed=["global", "regional"]), RollingVariantPlanCodeLengthRule(max_length=1000), RollingVariantPlanApprovedGuardRule(limit=9.8)],
    )


class RollingVariantPlanStore(Protocol):
    """Keeps rolling variant plans by code."""

    def find(self, code: str) -> RollingVariantPlan | None: ...

    def save(self, item: RollingVariantPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingVariantPlan]: ...


@dataclass
class MemoryRollingVariantPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingVariantPlan]
    order: list[str]

    def find(self, code: str) -> RollingVariantPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingVariantPlan) -> None:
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

    def list(self) -> list[RollingVariantPlan]:
        out: list[RollingVariantPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_variant_plan_store() -> RollingVariantPlanStore:
    return MemoryRollingVariantPlanStore(items={}, order=[])


@dataclass
class CachedRollingVariantPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingVariantPlanStore
    entries: dict[str, RollingVariantPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingVariantPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingVariantPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingVariantPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingVariantPlan]:
        return self.inner.list()


def new_cached_rolling_variant_plan_store(
    inner: MemoryRollingVariantPlanStore,
    ttl: int,
    clock: Clock,
) -> RollingVariantPlanStore:
    return CachedRollingVariantPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingVariantPlanQuery:
    """Selects rolling variant plans. Empty fields match all."""

    region: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingVariantPlan) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingVariantPlan]) -> list[RollingVariantPlan]:
        matched: list[RollingVariantPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_variant_plans(
    store: RollingVariantPlanStore,
    query: RollingVariantPlanQuery,
) -> list[RollingVariantPlan]:
    return query.apply(store.list())


class RollingVariantPlanStep(Protocol):
    """One step of the rolling variant plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingVariantPlan, value: float) -> float: ...


@dataclass
class TieredRollingVariantPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingVariantPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRollingVariantPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingVariantPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollingVariantPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingVariantPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingVariantPlanEngine:
    """Runs the rolling variant plan steps in order and keeps a trace of each."""

    steps: list[RollingVariantPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingVariantPlan) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingVariantPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_variant_plan_engine() -> RollingVariantPlanEngine:
    return RollingVariantPlanEngine(
        steps=[TieredRollingVariantPlanAdjuster(bounds=[3686.0, 6224.0, 9667.0], rates=[0.91, 0.97, 1.02]), PercentRollingVariantPlanAdjuster(percent=-18.9), CapRollingVariantPlanAdjuster(cap=49589.0)],
        trace=[],
        floor=3.2,
        ceiling=84946.5,
    )


@dataclass
class RollingVariantPlanView:
    """How screens and exports show a rolling variant plan."""

    code: str
    label: str
    notes: str
    margin_text: str
    region: str
    approved: str
    schema_version: str
    freshness_hours: str
    status_label: str


def to_rolling_variant_plan_view(item: RollingVariantPlan) -> RollingVariantPlanView:
    return RollingVariantPlanView(
        code=item.code,
        label=truncate(item.label, 80),
        notes=item.notes,
        margin_text=format(item.margin, ".2f"),
        region=item.region,
        approved=f"{item.approved}",
        schema_version=str(item.schema_version),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_variant_plan_views(items: list[RollingVariantPlan]) -> list[RollingVariantPlanView]:
    views: list[RollingVariantPlanView] = []
    for item in items:
        views.append(to_rolling_variant_plan_view(item))
    return views


def sum_rolling_variant_plan_view(view: RollingVariantPlanView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_schema_version = int(view.schema_version)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_margin + float(parsed_schema_version) + float(parsed_freshness_hours)


@dataclass
class RollingVariantPlanReport:
    """Totals of rolling variant plans by region."""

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


def build_rolling_variant_plan_report(
    title: str,
    items: list[RollingVariantPlan],
    clock: Clock,
) -> RollingVariantPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return RollingVariantPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingVariantPlanService:
    """Moves rolling variant plans through their life cycle and keeps a journal of what it did."""

    store: RollingVariantPlanStore
    validator: RollingVariantPlanValidator
    clock: Clock
    journal: list[str]
    engine: RollingVariantPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling variant plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingVariantPlanStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling variant plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingVariantPlanStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling variant plan {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_rolling_variant_plan_service(store: RollingVariantPlanStore, clock: Clock) -> RollingVariantPlanService:
    return RollingVariantPlanService(
        store=store,
        validator=default_rolling_variant_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_variant_plan_engine(),
    )


def normalize_rolling_variant_plan_code(code: str) -> str:
    """Puts a rolling variant plan code in its canonical RVP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RVP-"):
        return clean
    return f"RVP-{clean.replace(' ', '-')}"


def rolling_variant_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_variant_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17201.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17201.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_analysis_scores_for_plan(items: list[AnalysisScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rolling_variant_plans_from_score(items: list[AnalysisScore]) -> list[RollingVariantPlan]:
    out: list[RollingVariantPlan] = []
    for item in items:
        derived = new_rolling_variant_plan(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def reconcile_rolling_variant_plan(item: RollingVariantPlan) -> str:
    return classify_analysis_review(item.net_exposure())
