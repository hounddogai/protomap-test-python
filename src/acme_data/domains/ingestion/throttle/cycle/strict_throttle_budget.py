"""Strict throttle budgets: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictThrottleBudgetStatus(StrEnum):
    """Where a strict throttle budget is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictThrottleBudget:
    """One strict throttle budget, with what the planners need to act on it."""

    code: str
    label: str
    null_ratio: float
    notes: str
    ceiling: float
    description: str
    active: bool
    visible: bool
    duration_minutes: int
    source: str
    status: StrictThrottleBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictThrottleBudgetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictThrottleBudgetStatus) -> bool:
        match self.status:
            case StrictThrottleBudgetStatus.OPEN:
                match next_:
                    case StrictThrottleBudgetStatus.RESOLVED | StrictThrottleBudgetStatus.ARCHIVED:
                        return True
                return False
            case StrictThrottleBudgetStatus.IN_REVIEW:
                match next_:
                    case StrictThrottleBudgetStatus.REOPENED | StrictThrottleBudgetStatus.ARCHIVED:
                        return True
                return False
            case StrictThrottleBudgetStatus.RESOLVED:
                return next_ == StrictThrottleBudgetStatus.REOPENED or next_ == StrictThrottleBudgetStatus.ARCHIVED
            case StrictThrottleBudgetStatus.REOPENED:
                return next_ == StrictThrottleBudgetStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictThrottleBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict throttle budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_value(self) -> float:
        return round(self.null_ratio * float(self.duration_minutes), 2)

    def copy(self) -> StrictThrottleBudget:
        return StrictThrottleBudget(
            code=self.code,
            label=self.label,
            null_ratio=self.null_ratio,
            notes=self.notes,
            ceiling=self.ceiling,
            description=self.description,
            active=self.active,
            visible=self.visible,
            duration_minutes=self.duration_minutes,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_strict_throttle_budget(code: str, label: str) -> StrictThrottleBudget:
    """Starts a strict throttle budget in status open."""
    return StrictThrottleBudget(
        code=code,
        label=label,
        null_ratio=0.0,
        notes="",
        ceiling=0.0,
        description="",
        active=False,
        visible=False,
        duration_minutes=0,
        source="",
        status=StrictThrottleBudgetStatus.OPEN,
    )


class StrictThrottleBudgetRule(Protocol):
    """A rule a strict throttle budget must pass. Check returns its problems, or none."""

    def check(self, item: StrictThrottleBudget) -> list[str]: ...


@dataclass
class StrictThrottleBudgetLabelLengthRule:
    max_length: int

    def check(self, item: StrictThrottleBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictThrottleBudgetRequiredNotesRule:
    message: str

    def check(self, item: StrictThrottleBudget) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictThrottleBudgetCodeLengthRule:
    max_length: int

    def check(self, item: StrictThrottleBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictThrottleBudgetNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: StrictThrottleBudget) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictThrottleBudgetValidator:
    """Runs every rule of a strict throttle budget."""

    rules: list[StrictThrottleBudgetRule]

    def validate(self, item: StrictThrottleBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictThrottleBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictThrottleBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_throttle_budget_validator() -> StrictThrottleBudgetValidator:
    return StrictThrottleBudgetValidator(
        rules=[StrictThrottleBudgetLabelLengthRule(max_length=16), StrictThrottleBudgetRequiredNotesRule(message="strict throttle budget needs this field"), StrictThrottleBudgetCodeLengthRule(max_length=120), StrictThrottleBudgetNullRatioRangeRule(min=7.9, max=1869.9)],
    )


class StrictThrottleBudgetStore(Protocol):
    """Keeps strict throttle budgets by code."""

    def find(self, code: str) -> StrictThrottleBudget | None: ...

    def save(self, item: StrictThrottleBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictThrottleBudget]: ...


@dataclass
class MemoryStrictThrottleBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictThrottleBudget]
    order: list[str]

    def find(self, code: str) -> StrictThrottleBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictThrottleBudget) -> None:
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

    def list(self) -> list[StrictThrottleBudget]:
        out: list[StrictThrottleBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_throttle_budget_store() -> StrictThrottleBudgetStore:
    return MemoryStrictThrottleBudgetStore(items={}, order=[])


@dataclass
class CachedStrictThrottleBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictThrottleBudgetStore
    entries: dict[str, StrictThrottleBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictThrottleBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictThrottleBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictThrottleBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictThrottleBudget]:
        return self.inner.list()


def new_cached_strict_throttle_budget_store(
    inner: MemoryStrictThrottleBudgetStore,
    ttl: int,
    clock: Clock,
) -> StrictThrottleBudgetStore:
    return CachedStrictThrottleBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictThrottleBudgetQuery:
    """Selects strict throttle budgets. Empty fields match all."""

    source: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictThrottleBudget) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictThrottleBudget]) -> list[StrictThrottleBudget]:
        matched: list[StrictThrottleBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_throttle_budgets(
    store: StrictThrottleBudgetStore,
    query: StrictThrottleBudgetQuery,
) -> list[StrictThrottleBudget]:
    return query.apply(store.list())


class StrictThrottleBudgetFactor(Protocol):
    """One step of the strict throttle budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictThrottleBudget, value: float) -> float: ...


@dataclass
class StrictThrottleBudgetNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: StrictThrottleBudget, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class RoundingStrictThrottleBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictThrottleBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SourceStrictThrottleBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: StrictThrottleBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredStrictThrottleBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictThrottleBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictThrottleBudgetEngine:
    """Runs the strict throttle budget steps in order and keeps a trace of each."""

    steps: list[StrictThrottleBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictThrottleBudget) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictThrottleBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_throttle_budget_engine() -> StrictThrottleBudgetEngine:
    return StrictThrottleBudgetEngine(
        steps=[StrictThrottleBudgetNullRatioOffsetAdjuster(weight=1.16), RoundingStrictThrottleBudgetAdjuster(step=0.25), SourceStrictThrottleBudgetAdjuster(factors={"east": 1.31, "retail": 1.3}), TieredStrictThrottleBudgetAdjuster(bounds=[4333.0, 5131.0, 9390.0], rates=[1.09, 0.82, 0.97])],
        trace=[],
        floor=2.5,
        ceiling=12811.6,
    )


@dataclass
class StrictThrottleBudgetView:
    """How screens and exports show a strict throttle budget."""

    code: str
    label: str
    null_ratio: str
    notes: str
    ceiling: str
    description: str
    active_text: str
    visible_text: str
    duration_minutes: str
    source_text: str
    status_label: str


def to_strict_throttle_budget_view(item: StrictThrottleBudget) -> StrictThrottleBudgetView:
    return StrictThrottleBudgetView(
        code=item.code,
        label=item.label,
        null_ratio=format(item.null_ratio, ".2f"),
        notes=item.notes,
        ceiling=format(item.ceiling, ".2f"),
        description=item.description,
        active_text=f"{item.active}",
        visible_text=f"{item.visible}",
        duration_minutes=str(item.duration_minutes),
        source_text=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_strict_throttle_budget_views(items: list[StrictThrottleBudget]) -> list[StrictThrottleBudgetView]:
    views: list[StrictThrottleBudgetView] = []
    for item in items:
        views.append(to_strict_throttle_budget_view(item))
    return views


def sum_strict_throttle_budget_view(view: StrictThrottleBudgetView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_ceiling = float(view.ceiling)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_null_ratio + parsed_ceiling + float(parsed_duration_minutes)


@dataclass
class StrictThrottleBudgetReport:
    """Totals of strict throttle budgets by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_strict_throttle_budget_report(
    title: str,
    items: list[StrictThrottleBudget],
    clock: Clock,
) -> StrictThrottleBudgetReport:
    groups: dict[str, list[StrictThrottleBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictThrottleBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return StrictThrottleBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_strict_throttle_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_strict_throttle_budget_code(code: str) -> str:
    """Puts a strict throttle budget code in its canonical STB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STB-"):
        return clean
    return f"STB-{clean.replace(' ', '-')}"


def strict_throttle_budget_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_strict_throttle_budget(score: float) -> str:
    """Names the band a strict throttle budget score falls in."""
    if score < 4.3:
        return "minimal"
    if score < 17.2:
        return "elevated"
    if score < 73.3:
        return "ok"
    if score < 94.1:
        return "high"
    return "medium"
