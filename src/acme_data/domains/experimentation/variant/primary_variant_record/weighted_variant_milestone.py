"""Weighted variant milestones: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedVariantMilestoneStatus(StrEnum):
    """Where a weighted variant milestone is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedVariantMilestone:
    """A weighted variant milestone. Its code is unique within a tenant."""

    code: str
    title: str
    quantity: int
    score: float
    limit: int
    status: WeightedVariantMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedVariantMilestoneStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedVariantMilestoneStatus) -> bool:
        match self.status:
            case WeightedVariantMilestoneStatus.CREATED:
                return next_ == WeightedVariantMilestoneStatus.PUBLISHED
            case WeightedVariantMilestoneStatus.VALIDATED:
                match next_:
                    case WeightedVariantMilestoneStatus.PUBLISHED | WeightedVariantMilestoneStatus.RETIRED:
                        return True
                return False
            case WeightedVariantMilestoneStatus.PUBLISHED:
                return next_ == WeightedVariantMilestoneStatus.RETIRED
        return False

    def move_to(self, next_: WeightedVariantMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted variant milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_volume(self) -> float:
        return round(float(self.quantity) - self.score, 2)

    def copy(self) -> WeightedVariantMilestone:
        return WeightedVariantMilestone(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            score=self.score,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_variant_milestone(code: str, title: str) -> WeightedVariantMilestone:
    """Starts a weighted variant milestone in status created."""
    return WeightedVariantMilestone(
        code=code,
        title=title,
        quantity=0,
        score=0.0,
        limit=0,
        status=WeightedVariantMilestoneStatus.CREATED,
    )


class WeightedVariantMilestoneRule(Protocol):
    """A rule a weighted variant milestone must pass. Check returns its problems, or none."""

    def check(self, item: WeightedVariantMilestone) -> list[str]: ...


@dataclass
class WeightedVariantMilestoneScoreRangeRule:
    min: float
    max: float

    def check(self, item: WeightedVariantMilestone) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedVariantMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: WeightedVariantMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedVariantMilestoneAllowedTitleRule:
    allowed: list[str]

    def check(self, item: WeightedVariantMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is too long"]
        return []


@dataclass
class WeightedVariantMilestoneQuantityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedVariantMilestone) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedVariantMilestoneRequiredTitleRule:
    message: str

    def check(self, item: WeightedVariantMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedVariantMilestoneValidator:
    """Runs every rule of a weighted variant milestone."""

    rules: list[WeightedVariantMilestoneRule]

    def validate(self, item: WeightedVariantMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedVariantMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedVariantMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_variant_milestone_validator() -> WeightedVariantMilestoneValidator:
    return WeightedVariantMilestoneValidator(
        rules=[WeightedVariantMilestoneScoreRangeRule(min=1.0, max=4606.9), WeightedVariantMilestoneCodePrefixRule(prefix="REF"), WeightedVariantMilestoneAllowedTitleRule(allowed=["manual", "weighted", "batched"]), WeightedVariantMilestoneQuantityRangeRule(min=120, max=3600), WeightedVariantMilestoneRequiredTitleRule(message="weighted variant milestone needs this field")],
    )


class WeightedVariantMilestoneStore(Protocol):
    """Keeps weighted variant milestones by code."""

    def find(self, code: str) -> WeightedVariantMilestone | None: ...

    def save(self, item: WeightedVariantMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedVariantMilestone]: ...


@dataclass
class MemoryWeightedVariantMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedVariantMilestone]
    order: list[str]

    def find(self, code: str) -> WeightedVariantMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedVariantMilestone) -> None:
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

    def list(self) -> list[WeightedVariantMilestone]:
        out: list[WeightedVariantMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_variant_milestone_store() -> WeightedVariantMilestoneStore:
    return MemoryWeightedVariantMilestoneStore(items={}, order=[])


@dataclass
class CachedWeightedVariantMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedVariantMilestoneStore
    entries: dict[str, WeightedVariantMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedVariantMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedVariantMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedVariantMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedVariantMilestone]:
        return self.inner.list()


def new_cached_weighted_variant_milestone_store(
    inner: MemoryWeightedVariantMilestoneStore,
    ttl: int,
    clock: Clock,
) -> WeightedVariantMilestoneStore:
    return CachedWeightedVariantMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedVariantMilestoneQuery:
    """Selects weighted variant milestones. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedVariantMilestone) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedVariantMilestone]) -> list[WeightedVariantMilestone]:
        matched: list[WeightedVariantMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_variant_milestones(
    store: WeightedVariantMilestoneStore,
    query: WeightedVariantMilestoneQuery,
) -> list[WeightedVariantMilestone]:
    return query.apply(store.list())


class WeightedVariantMilestoneAdjuster(Protocol):
    """One step of the weighted variant milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedVariantMilestone, value: float) -> float: ...


@dataclass
class RoundingWeightedVariantMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedVariantMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumWeightedVariantMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedVariantMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedVariantMilestoneScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: WeightedVariantMilestone, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class TieredWeightedVariantMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedVariantMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleWeightedVariantMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WeightedVariantMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentWeightedVariantMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedVariantMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedVariantMilestoneEngine:
    """Runs the weighted variant milestone steps in order and keeps a trace of each."""

    steps: list[WeightedVariantMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedVariantMilestone) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedVariantMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_variant_milestone_engine() -> WeightedVariantMilestoneEngine:
    return WeightedVariantMilestoneEngine(
        steps=[RoundingWeightedVariantMilestoneAdjuster(step=1.0), MinimumWeightedVariantMilestoneAdjuster(minimum=4.7), WeightedVariantMilestoneScoreOffsetAdjuster(weight=1.16), TieredWeightedVariantMilestoneAdjuster(bounds=[1811.0, 6719.0], rates=[1.12, 0.91]), TitleWeightedVariantMilestoneAdjuster(factors={"east": 0.94, "online": 1.3}), PercentWeightedVariantMilestoneAdjuster(percent=1.3)],
        trace=[],
        floor=1.9,
        ceiling=80736.0,
    )


@dataclass
class WeightedVariantMilestoneView:
    """How screens and exports show a weighted variant milestone."""

    code: str
    title: str
    quantity_text: str
    score: str
    limit: str
    status_label: str


def to_weighted_variant_milestone_view(item: WeightedVariantMilestone) -> WeightedVariantMilestoneView:
    return WeightedVariantMilestoneView(
        code=item.code,
        title=item.title,
        quantity_text=str(item.quantity),
        score=format(item.score, ".2f"),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_variant_milestone_views(
    items: list[WeightedVariantMilestone],
) -> list[WeightedVariantMilestoneView]:
    views: list[WeightedVariantMilestoneView] = []
    for item in items:
        views.append(to_weighted_variant_milestone_view(item))
    return views


def sum_weighted_variant_milestone_view(view: WeightedVariantMilestoneView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_score = float(view.score)
    parsed_limit = int(view.limit)
    return float(parsed_quantity) + parsed_score + float(parsed_limit)


@dataclass
class WeightedVariantMilestoneReport:
    """Totals of weighted variant milestones by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_weighted_variant_milestone_report(
    title: str,
    items: list[WeightedVariantMilestone],
    clock: Clock,
) -> WeightedVariantMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return WeightedVariantMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedVariantMilestoneService:
    """Moves weighted variant milestones through their life cycle and keeps a journal of what it did."""

    store: WeightedVariantMilestoneStore
    validator: WeightedVariantMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: WeightedVariantMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted variant milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedVariantMilestoneStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted variant milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedVariantMilestoneStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted variant milestone {code} not found")
        result = self.engine.compute(item)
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


def new_weighted_variant_milestone_service(
    store: WeightedVariantMilestoneStore,
    clock: Clock,
) -> WeightedVariantMilestoneService:
    return WeightedVariantMilestoneService(
        store=store,
        validator=default_weighted_variant_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_variant_milestone_engine(),
    )


def normalize_weighted_variant_milestone_code(code: str) -> str:
    """Puts a weighted variant milestone code in its canonical WVM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WVM-"):
        return clean
    return f"WVM-{clean.replace(' ', '-')}"


def weighted_variant_milestone_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
