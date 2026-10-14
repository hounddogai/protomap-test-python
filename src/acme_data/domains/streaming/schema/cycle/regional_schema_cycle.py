"""Regional schema cycles: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.threshold.dead_letter_review import DeadLetterReview
from acme_data.domains.streaming.dead_letter.threshold.dead_letter_threshold import dead_letter_threshold_bucket
from acme_data.domains.streaming.topic.variance.lenient_topic_variance import classify_lenient_topic_variance
from acme_data.domains.streaming.topic.variance.topic_summary import TopicSummary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalSchemaCycleStatus(StrEnum):
    """Where a regional schema cycle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalSchemaCycle:
    """A regional schema cycle as the schema team keeps it."""

    code: str
    label: str
    approved: bool
    cost: float
    visible: bool
    status: RegionalSchemaCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalSchemaCycleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalSchemaCycleStatus) -> bool:
        match self.status:
            case RegionalSchemaCycleStatus.REQUESTED:
                return next_ == RegionalSchemaCycleStatus.GRANTED
            case RegionalSchemaCycleStatus.GRANTED:
                match next_:
                    case RegionalSchemaCycleStatus.REVOKED:
                        return True
                return False
            case RegionalSchemaCycleStatus.REVOKED:
                return next_ == RegionalSchemaCycleStatus.EXPIRED
        return False

    def move_to(self, next_: RegionalSchemaCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional schema cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.cost

    def copy(self) -> RegionalSchemaCycle:
        return RegionalSchemaCycle(
            code=self.code,
            label=self.label,
            approved=self.approved,
            cost=self.cost,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_schema_cycle(code: str, label: str) -> RegionalSchemaCycle:
    """Starts a regional schema cycle in status requested."""
    return RegionalSchemaCycle(
        code=code,
        label=label,
        approved=False,
        cost=0.0,
        visible=False,
        status=RegionalSchemaCycleStatus.REQUESTED,
    )


class RegionalSchemaCycleRule(Protocol):
    """A rule a regional schema cycle must pass. Check returns its problems, or none."""

    def check(self, item: RegionalSchemaCycle) -> list[str]: ...


@dataclass
class RegionalSchemaCycleCostRangeRule:
    min: float
    max: float

    def check(self, item: RegionalSchemaCycle) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class RegionalSchemaCycleCodeLengthRule:
    max_length: int

    def check(self, item: RegionalSchemaCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalSchemaCycleRequiredLabelRule:
    message: str

    def check(self, item: RegionalSchemaCycle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalSchemaCycleAllowedLabelRule:
    allowed: list[str]

    def check(self, item: RegionalSchemaCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class RegionalSchemaCycleValidator:
    """Runs every rule of a regional schema cycle."""

    rules: list[RegionalSchemaCycleRule]

    def validate(self, item: RegionalSchemaCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalSchemaCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalSchemaCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_schema_cycle_validator() -> RegionalSchemaCycleValidator:
    return RegionalSchemaCycleValidator(
        rules=[RegionalSchemaCycleCostRangeRule(min=4.4, max=269.0), RegionalSchemaCycleCodeLengthRule(max_length=255), RegionalSchemaCycleRequiredLabelRule(message="regional schema cycle needs an entry"), RegionalSchemaCycleAllowedLabelRule(allowed=["primary", "default", "fallback"])],
    )


class RegionalSchemaCycleStore(Protocol):
    """Keeps regional schema cycles by code."""

    def find(self, code: str) -> RegionalSchemaCycle | None: ...

    def save(self, item: RegionalSchemaCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalSchemaCycle]: ...


@dataclass
class MemoryRegionalSchemaCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalSchemaCycle]
    order: list[str]

    def find(self, code: str) -> RegionalSchemaCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalSchemaCycle) -> None:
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

    def list(self) -> list[RegionalSchemaCycle]:
        out: list[RegionalSchemaCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_schema_cycle_store() -> RegionalSchemaCycleStore:
    return MemoryRegionalSchemaCycleStore(items={}, order=[])


@dataclass
class CachedRegionalSchemaCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalSchemaCycleStore
    entries: dict[str, RegionalSchemaCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalSchemaCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalSchemaCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalSchemaCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalSchemaCycle]:
        return self.inner.list()


def new_cached_regional_schema_cycle_store(
    inner: MemoryRegionalSchemaCycleStore,
    ttl: int,
    clock: Clock,
) -> RegionalSchemaCycleStore:
    return CachedRegionalSchemaCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalSchemaCycleQuery:
    """Selects regional schema cycles. Empty fields match all."""

    label: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalSchemaCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalSchemaCycle]) -> list[RegionalSchemaCycle]:
        matched: list[RegionalSchemaCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_schema_cycles(
    store: RegionalSchemaCycleStore,
    query: RegionalSchemaCycleQuery,
) -> list[RegionalSchemaCycle]:
    return query.apply(store.list())


class RegionalSchemaCycleStep(Protocol):
    """One step of the regional schema cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalSchemaCycle, value: float) -> float: ...


@dataclass
class CapRegionalSchemaCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalSchemaCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRegionalSchemaCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalSchemaCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalSchemaCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalSchemaCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRegionalSchemaCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalSchemaCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRegionalSchemaCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalSchemaCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRegionalSchemaCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalSchemaCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalSchemaCycleEngine:
    """Runs the regional schema cycle steps in order and keeps a trace of each."""

    steps: list[RegionalSchemaCycleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalSchemaCycle) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalSchemaCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_schema_cycle_engine(flags: Registry) -> RegionalSchemaCycleEngine:
    return RegionalSchemaCycleEngine(
        steps=[CapRegionalSchemaCycleAdjuster(cap=19585.0), FlaggedRegionalSchemaCycleAdjuster(flags=flags, flag="regional-schema-cycle-default", percent=1.1), RoundingRegionalSchemaCycleAdjuster(step=0.25), PercentRegionalSchemaCycleAdjuster(percent=19.0), TieredRegionalSchemaCycleAdjuster(bounds=[3012.0, 4029.0, 8595.0, 8796.0], rates=[1.0, 1.02, 1.0, 1.11]), MinimumRegionalSchemaCycleAdjuster(minimum=12.6)],
        trace=[],
        floor=2.7,
        ceiling=54343.5,
    )


@dataclass
class RegionalSchemaCycleView:
    """How screens and exports show a regional schema cycle."""

    code_text: str
    label: str
    approved: str
    cost_text: str
    visible_text: str
    status_label: str


def to_regional_schema_cycle_view(item: RegionalSchemaCycle) -> RegionalSchemaCycleView:
    return RegionalSchemaCycleView(
        code_text=item.code,
        label=truncate(item.label, 40),
        approved=f"{item.approved}",
        cost_text=format(item.cost, ".2f"),
        visible_text=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_regional_schema_cycle_views(items: list[RegionalSchemaCycle]) -> list[RegionalSchemaCycleView]:
    views: list[RegionalSchemaCycleView] = []
    for item in items:
        views.append(to_regional_schema_cycle_view(item))
    return views


def sum_regional_schema_cycle_view(view: RegionalSchemaCycleView) -> float:
    parsed_cost = float(view.cost_text)
    return parsed_cost


@dataclass
class RegionalSchemaCycleReport:
    """Totals of regional schema cycles by label."""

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


def build_regional_schema_cycle_report(
    title: str,
    items: list[RegionalSchemaCycle],
    clock: Clock,
) -> RegionalSchemaCycleReport:
    groups: dict[str, list[RegionalSchemaCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalSchemaCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return RegionalSchemaCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalSchemaCycleService:
    """Moves regional schema cycles through their life cycle and keeps a journal of what it did."""

    store: RegionalSchemaCycleStore
    validator: RegionalSchemaCycleValidator
    clock: Clock
    journal: list[str]
    engine: RegionalSchemaCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional schema cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalSchemaCycleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional schema cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalSchemaCycleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional schema cycle {code} not found")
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


def new_regional_schema_cycle_service(
    store: RegionalSchemaCycleStore,
    clock: Clock,
    flags: Registry,
) -> RegionalSchemaCycleService:
    return RegionalSchemaCycleService(
        store=store,
        validator=default_regional_schema_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_schema_cycle_engine(flags),
    )


def normalize_regional_schema_cycle_code(code: str) -> str:
    """Puts a regional schema cycle code in its canonical RSC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSC-"):
        return clean
    return f"RSC-{clean.replace(' ', '-')}"


def classify_regional_schema_cycle(score: float) -> str:
    """Names the band a regional schema cycle score falls in."""
    if score < 70.4:
        return "ok"
    if score < 97.9:
        return "critical"
    return "minimal"


def summarize_topic_summaries_for_cycle(items: list[TopicSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_regional_schema_cycles_from_summary(items: list[TopicSummary]) -> list[RegionalSchemaCycle]:
    out: list[RegionalSchemaCycle] = []
    for item in items:
        derived = new_regional_schema_cycle(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_regional_schema_cycle(item: RegionalSchemaCycle) -> str:
    return classify_lenient_topic_variance(item.measured_value())


def summarize_dead_letter_reviews_for_cycle(items: list[DeadLetterReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_regional_schema_cycles_from_review(items: list[DeadLetterReview]) -> list[RegionalSchemaCycle]:
    out: list[RegionalSchemaCycle] = []
    for item in items:
        derived = new_regional_schema_cycle(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_regional_schema_cycle(item: RegionalSchemaCycle) -> str:
    return dead_letter_threshold_bucket(item.measured_value())
