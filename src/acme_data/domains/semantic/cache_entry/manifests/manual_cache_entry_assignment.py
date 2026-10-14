"""Manual cache entry assignments: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualCacheEntryAssignmentStatus(StrEnum):
    """Where a manual cache entry assignment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualCacheEntryAssignment:
    """One manual cache entry assignment, with what the planners need to act on it."""

    code: str
    label: str
    summary: str
    rate: float
    accuracy: float
    status: ManualCacheEntryAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualCacheEntryAssignmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualCacheEntryAssignmentStatus) -> bool:
        match self.status:
            case ManualCacheEntryAssignmentStatus.REQUESTED:
                return next_ == ManualCacheEntryAssignmentStatus.GRANTED
            case ManualCacheEntryAssignmentStatus.GRANTED:
                return next_ == ManualCacheEntryAssignmentStatus.REVOKED or next_ == ManualCacheEntryAssignmentStatus.EXPIRED
            case ManualCacheEntryAssignmentStatus.REVOKED:
                match next_:
                    case ManualCacheEntryAssignmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualCacheEntryAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual cache entry assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_total(self) -> float:
        return round(self.accuracy * self.rate, 2)

    def copy(self) -> ManualCacheEntryAssignment:
        return ManualCacheEntryAssignment(
            code=self.code,
            label=self.label,
            summary=self.summary,
            rate=self.rate,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_cache_entry_assignment(code: str, label: str) -> ManualCacheEntryAssignment:
    """Starts a manual cache entry assignment in status requested."""
    return ManualCacheEntryAssignment(
        code=code,
        label=label,
        summary="",
        rate=0.0,
        accuracy=0.0,
        status=ManualCacheEntryAssignmentStatus.REQUESTED,
    )


class ManualCacheEntryAssignmentRule(Protocol):
    """A rule a manual cache entry assignment must pass. Check returns its problems, or none."""

    def check(self, item: ManualCacheEntryAssignment) -> list[str]: ...


@dataclass
class ManualCacheEntryAssignmentRequiredLabelRule:
    message: str

    def check(self, item: ManualCacheEntryAssignment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualCacheEntryAssignmentRequiredCodeRule:
    message: str

    def check(self, item: ManualCacheEntryAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualCacheEntryAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: ManualCacheEntryAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualCacheEntryAssignmentRateRangeRule:
    min: float
    max: float

    def check(self, item: ManualCacheEntryAssignment) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class ManualCacheEntryAssignmentValidator:
    """Runs every rule of a manual cache entry assignment."""

    rules: list[ManualCacheEntryAssignmentRule]

    def validate(self, item: ManualCacheEntryAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualCacheEntryAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualCacheEntryAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_cache_entry_assignment_validator() -> ManualCacheEntryAssignmentValidator:
    return ManualCacheEntryAssignmentValidator(
        rules=[ManualCacheEntryAssignmentRequiredLabelRule(message="manual cache entry assignment needs a value"), ManualCacheEntryAssignmentRequiredCodeRule(message="manual cache entry assignment needs this field"), ManualCacheEntryAssignmentCodeLengthRule(max_length=255), ManualCacheEntryAssignmentRateRangeRule(min=6.0, max=3682.7)],
    )


class ManualCacheEntryAssignmentStore(Protocol):
    """Keeps manual cache entry assignments by code."""

    def find(self, code: str) -> ManualCacheEntryAssignment | None: ...

    def save(self, item: ManualCacheEntryAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualCacheEntryAssignment]: ...


@dataclass
class MemoryManualCacheEntryAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualCacheEntryAssignment]
    order: list[str]

    def find(self, code: str) -> ManualCacheEntryAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualCacheEntryAssignment) -> None:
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

    def list(self) -> list[ManualCacheEntryAssignment]:
        out: list[ManualCacheEntryAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_cache_entry_assignment_store() -> ManualCacheEntryAssignmentStore:
    return MemoryManualCacheEntryAssignmentStore(items={}, order=[])


@dataclass
class CachedManualCacheEntryAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualCacheEntryAssignmentStore
    entries: dict[str, ManualCacheEntryAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualCacheEntryAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualCacheEntryAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualCacheEntryAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualCacheEntryAssignment]:
        return self.inner.list()


def new_cached_manual_cache_entry_assignment_store(
    inner: MemoryManualCacheEntryAssignmentStore,
    ttl: int,
    clock: Clock,
) -> ManualCacheEntryAssignmentStore:
    return CachedManualCacheEntryAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualCacheEntryAssignmentQuery:
    """Selects manual cache entry assignments. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualCacheEntryAssignment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualCacheEntryAssignment]) -> list[ManualCacheEntryAssignment]:
        matched: list[ManualCacheEntryAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_cache_entry_assignments(
    store: ManualCacheEntryAssignmentStore,
    query: ManualCacheEntryAssignmentQuery,
) -> list[ManualCacheEntryAssignment]:
    return query.apply(store.list())


class ManualCacheEntryAssignmentAdjuster(Protocol):
    """One step of the manual cache entry assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualCacheEntryAssignment, value: float) -> float: ...


@dataclass
class RoundingManualCacheEntryAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualCacheEntryAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelManualCacheEntryAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ManualCacheEntryAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredManualCacheEntryAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualCacheEntryAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumManualCacheEntryAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualCacheEntryAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualCacheEntryAssignmentEngine:
    """Runs the manual cache entry assignment steps in order and keeps a trace of each."""

    steps: list[ManualCacheEntryAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualCacheEntryAssignment) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualCacheEntryAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_cache_entry_assignment_engine() -> ManualCacheEntryAssignmentEngine:
    return ManualCacheEntryAssignmentEngine(
        steps=[RoundingManualCacheEntryAssignmentAdjuster(step=0.1), LabelManualCacheEntryAssignmentAdjuster(factors={"online": 1.38, "central": 0.72, "east": 0.86}), TieredManualCacheEntryAssignmentAdjuster(bounds=[5336.0, 5816.0, 6568.0, 7948.0], rates=[1.0, 0.89, 1.04, 0.82]), MinimumManualCacheEntryAssignmentAdjuster(minimum=16.4)],
        trace=[],
        floor=0.5,
        ceiling=84089.0,
    )


@dataclass
class ManualCacheEntryAssignmentView:
    """How screens and exports show a manual cache entry assignment."""

    code_text: str
    label: str
    summary: str
    rate_text: str
    accuracy: str
    status_label: str


def to_manual_cache_entry_assignment_view(item: ManualCacheEntryAssignment) -> ManualCacheEntryAssignmentView:
    return ManualCacheEntryAssignmentView(
        code_text=truncate(item.code, 64),
        label=item.label,
        summary=item.summary,
        rate_text=format(item.rate, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_cache_entry_assignment_views(
    items: list[ManualCacheEntryAssignment],
) -> list[ManualCacheEntryAssignmentView]:
    views: list[ManualCacheEntryAssignmentView] = []
    for item in items:
        views.append(to_manual_cache_entry_assignment_view(item))
    return views


def sum_manual_cache_entry_assignment_view(view: ManualCacheEntryAssignmentView) -> float:
    parsed_rate = float(view.rate_text)
    parsed_accuracy = float(view.accuracy)
    return parsed_rate + parsed_accuracy


@dataclass
class ManualCacheEntryAssignmentReport:
    """Totals of manual cache entry assignments by label."""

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


def build_manual_cache_entry_assignment_report(
    title: str,
    items: list[ManualCacheEntryAssignment],
    clock: Clock,
) -> ManualCacheEntryAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return ManualCacheEntryAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualCacheEntryAssignmentDesk:
    """Moves manual cache entry assignments through their life cycle and keeps a journal of what it did."""

    store: ManualCacheEntryAssignmentStore
    validator: ManualCacheEntryAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: ManualCacheEntryAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual cache entry assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualCacheEntryAssignmentStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual cache entry assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualCacheEntryAssignmentStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual cache entry assignment {code} not found")
        result = self.engine.price(item)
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


def new_manual_cache_entry_assignment_desk(
    store: ManualCacheEntryAssignmentStore,
    clock: Clock,
) -> ManualCacheEntryAssignmentDesk:
    return ManualCacheEntryAssignmentDesk(
        store=store,
        validator=default_manual_cache_entry_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_cache_entry_assignment_engine(),
    )


def probe_manual_cache_entry_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-cache-entry-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_cache_entry_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22332.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22332.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_cache_entry_assignment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_manual_cache_entry_assignment(score: float) -> str:
    """Names the band a manual cache entry assignment score falls in."""
    if score < 8.1:
        return "medium"
    if score < 77.9:
        return "watch"
    return "elevated"
