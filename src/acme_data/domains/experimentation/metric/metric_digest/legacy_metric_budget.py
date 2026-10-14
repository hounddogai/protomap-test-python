"""Legacy metric budgets: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyMetricBudgetStatus(StrEnum):
    """Where a legacy metric budget is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyMetricBudget:
    """A legacy metric budget. Its code is unique within a tenant."""

    code: str
    label: str
    window_days: int
    timezone: str
    version: int
    floor_value: float
    phone: str
    status: LegacyMetricBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyMetricBudgetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyMetricBudgetStatus) -> bool:
        match self.status:
            case LegacyMetricBudgetStatus.REQUESTED:
                return next_ == LegacyMetricBudgetStatus.GRANTED
            case LegacyMetricBudgetStatus.GRANTED:
                return next_ == LegacyMetricBudgetStatus.REVOKED or next_ == LegacyMetricBudgetStatus.EXPIRED
            case LegacyMetricBudgetStatus.REVOKED:
                return next_ == LegacyMetricBudgetStatus.EXPIRED
        return False

    def move_to(self, next_: LegacyMetricBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy metric budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'legacy metric budget'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.window_days) + self.floor_value, 2)

    def copy(self) -> LegacyMetricBudget:
        return LegacyMetricBudget(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            timezone=self.timezone,
            version=self.version,
            floor_value=self.floor_value,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_metric_budget(code: str, label: str) -> LegacyMetricBudget:
    """Starts a legacy metric budget in status requested."""
    return LegacyMetricBudget(
        code=code,
        label=label,
        window_days=0,
        timezone="",
        version=0,
        floor_value=0.0,
        phone="",
        status=LegacyMetricBudgetStatus.REQUESTED,
    )


class LegacyMetricBudgetRule(Protocol):
    """A rule a legacy metric budget must pass. Check returns its problems, or none."""

    def check(self, item: LegacyMetricBudget) -> list[str]: ...


@dataclass
class LegacyMetricBudgetCodeLengthRule:
    max_length: int

    def check(self, item: LegacyMetricBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMetricBudgetRequiredPhoneRule:
    message: str

    def check(self, item: LegacyMetricBudget) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMetricBudgetPhoneLengthRule:
    max_length: int

    def check(self, item: LegacyMetricBudget) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMetricBudgetRequiredTimezoneRule:
    message: str

    def check(self, item: LegacyMetricBudget) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMetricBudgetValidator:
    """Runs every rule of a legacy metric budget."""

    rules: list[LegacyMetricBudgetRule]

    def validate(self, item: LegacyMetricBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyMetricBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyMetricBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_metric_budget_validator() -> LegacyMetricBudgetValidator:
    return LegacyMetricBudgetValidator(
        rules=[LegacyMetricBudgetCodeLengthRule(max_length=255), LegacyMetricBudgetRequiredPhoneRule(message="legacy metric budget needs this field"), LegacyMetricBudgetPhoneLengthRule(max_length=120), LegacyMetricBudgetRequiredTimezoneRule(message="legacy metric budget needs an entry")],
    )


class LegacyMetricBudgetStore(Protocol):
    """Keeps legacy metric budgets by code."""

    def find(self, code: str) -> LegacyMetricBudget | None: ...

    def save(self, item: LegacyMetricBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyMetricBudget]: ...


@dataclass
class MemoryLegacyMetricBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyMetricBudget]
    order: list[str]

    def find(self, code: str) -> LegacyMetricBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyMetricBudget) -> None:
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

    def list(self) -> list[LegacyMetricBudget]:
        out: list[LegacyMetricBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_metric_budget_store() -> LegacyMetricBudgetStore:
    return MemoryLegacyMetricBudgetStore(items={}, order=[])


@dataclass
class CachedLegacyMetricBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyMetricBudgetStore
    entries: dict[str, LegacyMetricBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyMetricBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyMetricBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyMetricBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyMetricBudget]:
        return self.inner.list()


def new_cached_legacy_metric_budget_store(
    inner: MemoryLegacyMetricBudgetStore,
    ttl: int,
    clock: Clock,
) -> LegacyMetricBudgetStore:
    return CachedLegacyMetricBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyMetricBudgetQuery:
    """Selects legacy metric budgets. Empty fields match all."""

    label: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyMetricBudget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyMetricBudget]) -> list[LegacyMetricBudget]:
        matched: list[LegacyMetricBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_metric_budgets(
    store: LegacyMetricBudgetStore,
    query: LegacyMetricBudgetQuery,
) -> list[LegacyMetricBudget]:
    return query.apply(store.list())


class LegacyMetricBudgetModifier(Protocol):
    """One step of the legacy metric budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyMetricBudget, value: float) -> float: ...


@dataclass
class LabelLegacyMetricBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LegacyMetricBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumLegacyMetricBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyMetricBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLegacyMetricBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyMetricBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLegacyMetricBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyMetricBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyMetricBudgetEngine:
    """Runs the legacy metric budget steps in order and keeps a trace of each."""

    steps: list[LegacyMetricBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyMetricBudget) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyMetricBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_metric_budget_engine() -> LegacyMetricBudgetEngine:
    return LegacyMetricBudgetEngine(
        steps=[LabelLegacyMetricBudgetAdjuster(factors={"retail": 1.32, "west": 0.98, "east": 1.03}), MinimumLegacyMetricBudgetAdjuster(minimum=37.6), CapLegacyMetricBudgetAdjuster(cap=4481.0), RoundingLegacyMetricBudgetAdjuster(step=1.0)],
        trace=[],
        floor=4.4,
        ceiling=66019.2,
    )


@dataclass
class LegacyMetricBudgetView:
    """How screens and exports show a legacy metric budget."""

    code: str
    label: str
    window_days: str
    timezone_text: str
    version: str
    floor_value: str
    phone: str
    status_label: str


def to_legacy_metric_budget_view(item: LegacyMetricBudget) -> LegacyMetricBudgetView:
    return LegacyMetricBudgetView(
        code=item.code,
        label=item.label,
        window_days=str(item.window_days),
        timezone_text=truncate(item.timezone, 64),
        version=str(item.version),
        floor_value=format(item.floor_value, ".2f"),
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_metric_budget_views(items: list[LegacyMetricBudget]) -> list[LegacyMetricBudgetView]:
    views: list[LegacyMetricBudgetView] = []
    for item in items:
        views.append(to_legacy_metric_budget_view(item))
    return views


def sum_legacy_metric_budget_view(view: LegacyMetricBudgetView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_version = int(view.version)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_window_days) + float(parsed_version) + parsed_floor_value


@dataclass
class LegacyMetricBudgetReport:
    """Totals of legacy metric budgets by label."""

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


def build_legacy_metric_budget_report(
    title: str,
    items: list[LegacyMetricBudget],
    clock: Clock,
) -> LegacyMetricBudgetReport:
    groups: dict[str, list[LegacyMetricBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyMetricBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return LegacyMetricBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyMetricBudgetDesk:
    """Moves legacy metric budgets through their life cycle and keeps a journal of what it did."""

    store: LegacyMetricBudgetStore
    validator: LegacyMetricBudgetValidator
    clock: Clock
    journal: list[str]
    engine: LegacyMetricBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy metric budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyMetricBudgetStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy metric budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyMetricBudgetStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy metric budget {code} not found")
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


def new_legacy_metric_budget_desk(store: LegacyMetricBudgetStore, clock: Clock) -> LegacyMetricBudgetDesk:
    return LegacyMetricBudgetDesk(
        store=store,
        validator=default_legacy_metric_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_metric_budget_engine(),
    )


def legacy_metric_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.14
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_legacy_metric_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
