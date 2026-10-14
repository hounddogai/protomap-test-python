"""Rolling certification drafts: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingCertificationDraftStatus(StrEnum):
    """Where a rolling certification draft is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingCertificationDraft:
    """One rolling certification draft, with what the planners need to act on it."""

    code: str
    name: str
    capacity: int
    summary: str
    accuracy: float
    maximum: float
    sample_rate: float
    external_ref: str
    label: str
    column: str
    quantity: int
    status: RollingCertificationDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingCertificationDraftStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingCertificationDraftStatus) -> bool:
        match self.status:
            case RollingCertificationDraftStatus.PLANNED:
                return next_ == RollingCertificationDraftStatus.IN_PROGRESS
            case RollingCertificationDraftStatus.SCHEDULED:
                return next_ == RollingCertificationDraftStatus.COMPLETED or next_ == RollingCertificationDraftStatus.CANCELLED
            case RollingCertificationDraftStatus.IN_PROGRESS:
                match next_:
                    case RollingCertificationDraftStatus.COMPLETED:
                        return True
                return False
            case RollingCertificationDraftStatus.COMPLETED:
                match next_:
                    case RollingCertificationDraftStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingCertificationDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling certification draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_load(self) -> float:
        return round(self.maximum - self.sample_rate, 2)

    def copy(self) -> RollingCertificationDraft:
        return RollingCertificationDraft(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            summary=self.summary,
            accuracy=self.accuracy,
            maximum=self.maximum,
            sample_rate=self.sample_rate,
            external_ref=self.external_ref,
            label=self.label,
            column=self.column,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_certification_draft(code: str, name: str) -> RollingCertificationDraft:
    """Starts a rolling certification draft in status planned."""
    return RollingCertificationDraft(
        code=code,
        name=name,
        capacity=0,
        summary="",
        accuracy=0.0,
        maximum=0.0,
        sample_rate=0.0,
        external_ref="",
        label="",
        column="",
        quantity=0,
        status=RollingCertificationDraftStatus.PLANNED,
    )


class RollingCertificationDraftRule(Protocol):
    """A rule a rolling certification draft must pass. Check returns its problems, or none."""

    def check(self, item: RollingCertificationDraft) -> list[str]: ...


@dataclass
class RollingCertificationDraftCapacityRangeRule:
    min: int
    max: int

    def check(self, item: RollingCertificationDraft) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingCertificationDraftRequiredNameRule:
    message: str

    def check(self, item: RollingCertificationDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingCertificationDraftAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: RollingCertificationDraft) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class RollingCertificationDraftCodePrefixRule:
    prefix: str

    def check(self, item: RollingCertificationDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingCertificationDraftSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: RollingCertificationDraft) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingCertificationDraftNameLengthRule:
    max_length: int

    def check(self, item: RollingCertificationDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingCertificationDraftValidator:
    """Runs every rule of a rolling certification draft."""

    rules: list[RollingCertificationDraftRule]

    def validate(self, item: RollingCertificationDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingCertificationDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingCertificationDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_certification_draft_validator() -> RollingCertificationDraftValidator:
    return RollingCertificationDraftValidator(
        rules=[RollingCertificationDraftCapacityRangeRule(min=16, max=120), RollingCertificationDraftRequiredNameRule(message="rolling certification draft needs an entry"), RollingCertificationDraftAccuracyRangeRule(min=8.1, max=3304.1), RollingCertificationDraftCodePrefixRule(prefix="Q"), RollingCertificationDraftSampleRateRangeRule(min=3.3, max=1788.4), RollingCertificationDraftNameLengthRule(max_length=16)],
    )


class RollingCertificationDraftStore(Protocol):
    """Keeps rolling certification drafts by code."""

    def find(self, code: str) -> RollingCertificationDraft | None: ...

    def save(self, item: RollingCertificationDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingCertificationDraft]: ...


@dataclass
class MemoryRollingCertificationDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingCertificationDraft]
    order: list[str]

    def find(self, code: str) -> RollingCertificationDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingCertificationDraft) -> None:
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

    def list(self) -> list[RollingCertificationDraft]:
        out: list[RollingCertificationDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_certification_draft_store() -> RollingCertificationDraftStore:
    return MemoryRollingCertificationDraftStore(items={}, order=[])


@dataclass
class CachedRollingCertificationDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingCertificationDraftStore
    entries: dict[str, RollingCertificationDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingCertificationDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingCertificationDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingCertificationDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingCertificationDraft]:
        return self.inner.list()


def new_cached_rolling_certification_draft_store(
    inner: MemoryRollingCertificationDraftStore,
    ttl: int,
    clock: Clock,
) -> RollingCertificationDraftStore:
    return CachedRollingCertificationDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingCertificationDraftQuery:
    """Selects rolling certification drafts. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingCertificationDraft) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingCertificationDraft]) -> list[RollingCertificationDraft]:
        matched: list[RollingCertificationDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_certification_drafts(
    store: RollingCertificationDraftStore,
    query: RollingCertificationDraftQuery,
) -> list[RollingCertificationDraft]:
    return query.apply(store.list())


class RollingCertificationDraftModifier(Protocol):
    """One step of the rolling certification draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingCertificationDraft, value: float) -> float: ...


@dataclass
class NameRollingCertificationDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RollingCertificationDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumRollingCertificationDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingCertificationDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingCertificationDraftAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: RollingCertificationDraft, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class TieredRollingCertificationDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingCertificationDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingCertificationDraftEngine:
    """Runs the rolling certification draft steps in order and keeps a trace of each."""

    steps: list[RollingCertificationDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingCertificationDraft) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingCertificationDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_certification_draft_engine() -> RollingCertificationDraftEngine:
    return RollingCertificationDraftEngine(
        steps=[NameRollingCertificationDraftAdjuster(factors={"online": 0.81, "central": 1.39}), MinimumRollingCertificationDraftAdjuster(minimum=7.7), RollingCertificationDraftAccuracyOffsetAdjuster(weight=0.01), TieredRollingCertificationDraftAdjuster(bounds=[553.0, 4727.0], rates=[0.95, 1.11])],
        trace=[],
        floor=1.3,
        ceiling=98245.2,
    )


@dataclass
class RollingCertificationDraftView:
    """How screens and exports show a rolling certification draft."""

    code: str
    name: str
    capacity: str
    summary: str
    accuracy: str
    maximum_text: str
    sample_rate: str
    external_ref: str
    label: str
    column: str
    quantity: str
    status_label: str


def to_rolling_certification_draft_view(item: RollingCertificationDraft) -> RollingCertificationDraftView:
    return RollingCertificationDraftView(
        code=item.code,
        name=item.name,
        capacity=str(item.capacity),
        summary=item.summary,
        accuracy=format(item.accuracy, ".2f"),
        maximum_text=format(item.maximum, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        external_ref=item.external_ref,
        label=item.label,
        column=truncate(item.column, 64),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_certification_draft_views(
    items: list[RollingCertificationDraft],
) -> list[RollingCertificationDraftView]:
    views: list[RollingCertificationDraftView] = []
    for item in items:
        views.append(to_rolling_certification_draft_view(item))
    return views


def sum_rolling_certification_draft_view(view: RollingCertificationDraftView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_accuracy = float(view.accuracy)
    parsed_maximum = float(view.maximum_text)
    return float(parsed_capacity) + parsed_accuracy + parsed_maximum


@dataclass
class RollingCertificationDraftReport:
    """Totals of rolling certification drafts by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_rolling_certification_draft_report(
    title: str,
    items: list[RollingCertificationDraft],
    clock: Clock,
) -> RollingCertificationDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return RollingCertificationDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingCertificationDraftWorkflow:
    """Moves rolling certification drafts through their life cycle and keeps a journal of what it did."""

    store: RollingCertificationDraftStore
    validator: RollingCertificationDraftValidator
    clock: Clock
    journal: list[str]
    engine: RollingCertificationDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling certification draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingCertificationDraftStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling certification draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingCertificationDraftStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling certification draft {code} not found")
        result = self.engine.evaluate(item)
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


def new_rolling_certification_draft_workflow(
    store: RollingCertificationDraftStore,
    clock: Clock,
) -> RollingCertificationDraftWorkflow:
    return RollingCertificationDraftWorkflow(
        store=store,
        validator=default_rolling_certification_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_certification_draft_engine(),
    )


def probe_rolling_certification_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-certification-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_certification_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78555.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78555.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_rolling_certification_draft(score: float) -> str:
    """Names the band a rolling certification draft score falls in."""
    if score < 33.0:
        return "watch"
    if score < 56.5:
        return "elevated"
    if score < 57.4:
        return "ok"
    return "high"
