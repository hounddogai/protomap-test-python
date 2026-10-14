"""Lenient experiment adjustments: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientExperimentAdjustmentStatus(StrEnum):
    """Where a lenient experiment adjustment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientExperimentAdjustment:
    """A lenient experiment adjustment. Its code is unique within a tenant."""

    code: str
    title: str
    amount: float
    job_id: str
    threshold: float
    active: bool
    accuracy: float
    visible: bool
    status: LenientExperimentAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientExperimentAdjustmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientExperimentAdjustmentStatus) -> bool:
        match self.status:
            case LenientExperimentAdjustmentStatus.REQUESTED:
                return next_ == LenientExperimentAdjustmentStatus.REVOKED or next_ == LenientExperimentAdjustmentStatus.EXPIRED
            case LenientExperimentAdjustmentStatus.GRANTED:
                return next_ == LenientExperimentAdjustmentStatus.REVOKED or next_ == LenientExperimentAdjustmentStatus.EXPIRED
            case LenientExperimentAdjustmentStatus.REVOKED:
                match next_:
                    case LenientExperimentAdjustmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientExperimentAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient experiment adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_exposure(self) -> float:
        return round(self.amount * self.threshold, 2)

    def copy(self) -> LenientExperimentAdjustment:
        return LenientExperimentAdjustment(
            code=self.code,
            title=self.title,
            amount=self.amount,
            job_id=self.job_id,
            threshold=self.threshold,
            active=self.active,
            accuracy=self.accuracy,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_experiment_adjustment(code: str, title: str) -> LenientExperimentAdjustment:
    """Starts a lenient experiment adjustment in status requested."""
    return LenientExperimentAdjustment(
        code=code,
        title=title,
        amount=0.0,
        job_id="",
        threshold=0.0,
        active=False,
        accuracy=0.0,
        visible=False,
        status=LenientExperimentAdjustmentStatus.REQUESTED,
    )


class LenientExperimentAdjustmentRule(Protocol):
    """A rule a lenient experiment adjustment must pass. Check returns its problems, or none."""

    def check(self, item: LenientExperimentAdjustment) -> list[str]: ...


@dataclass
class LenientExperimentAdjustmentThresholdRangeRule:
    min: float
    max: float

    def check(self, item: LenientExperimentAdjustment) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class LenientExperimentAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: LenientExperimentAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientExperimentAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: LenientExperimentAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientExperimentAdjustmentJobIdLengthRule:
    max_length: int

    def check(self, item: LenientExperimentAdjustment) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientExperimentAdjustmentValidator:
    """Runs every rule of a lenient experiment adjustment."""

    rules: list[LenientExperimentAdjustmentRule]

    def validate(self, item: LenientExperimentAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientExperimentAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientExperimentAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_experiment_adjustment_validator() -> LenientExperimentAdjustmentValidator:
    return LenientExperimentAdjustmentValidator(
        rules=[LenientExperimentAdjustmentThresholdRangeRule(min=5.5, max=4204.9), LenientExperimentAdjustmentCodeLengthRule(max_length=16), LenientExperimentAdjustmentCodePrefixRule(prefix="ACM"), LenientExperimentAdjustmentJobIdLengthRule(max_length=3600)],
    )


class LenientExperimentAdjustmentStore(Protocol):
    """Keeps lenient experiment adjustments by code."""

    def find(self, code: str) -> LenientExperimentAdjustment | None: ...

    def save(self, item: LenientExperimentAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientExperimentAdjustment]: ...


@dataclass
class MemoryLenientExperimentAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientExperimentAdjustment]
    order: list[str]

    def find(self, code: str) -> LenientExperimentAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientExperimentAdjustment) -> None:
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

    def list(self) -> list[LenientExperimentAdjustment]:
        out: list[LenientExperimentAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_experiment_adjustment_store() -> LenientExperimentAdjustmentStore:
    return MemoryLenientExperimentAdjustmentStore(items={}, order=[])


@dataclass
class CachedLenientExperimentAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientExperimentAdjustmentStore
    entries: dict[str, LenientExperimentAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientExperimentAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientExperimentAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientExperimentAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientExperimentAdjustment]:
        return self.inner.list()


def new_cached_lenient_experiment_adjustment_store(
    inner: MemoryLenientExperimentAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> LenientExperimentAdjustmentStore:
    return CachedLenientExperimentAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientExperimentAdjustmentQuery:
    """Selects lenient experiment adjustments. Empty fields match all."""

    title: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientExperimentAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientExperimentAdjustment]) -> list[LenientExperimentAdjustment]:
        matched: list[LenientExperimentAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_experiment_adjustments(
    store: LenientExperimentAdjustmentStore,
    query: LenientExperimentAdjustmentQuery,
) -> list[LenientExperimentAdjustment]:
    return query.apply(store.list())


class LenientExperimentAdjustmentAdjuster(Protocol):
    """One step of the lenient experiment adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientExperimentAdjustment, value: float) -> float: ...


@dataclass
class CapLenientExperimentAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientExperimentAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentLenientExperimentAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientExperimentAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedLenientExperimentAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientExperimentAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientExperimentAdjustmentEngine:
    """Runs the lenient experiment adjustment steps in order and keeps a trace of each."""

    steps: list[LenientExperimentAdjustmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientExperimentAdjustment) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientExperimentAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_experiment_adjustment_engine(flags: Registry) -> LenientExperimentAdjustmentEngine:
    return LenientExperimentAdjustmentEngine(
        steps=[CapLenientExperimentAdjustmentAdjuster(cap=30626.0), PercentLenientExperimentAdjustmentAdjuster(percent=21.8), FlaggedLenientExperimentAdjustmentAdjuster(flags=flags, flag="lenient-experiment-adjustment-strict", percent=5.5)],
        trace=[],
        floor=4.2,
        ceiling=9409.9,
    )


@dataclass
class LenientExperimentAdjustmentView:
    """How screens and exports show a lenient experiment adjustment."""

    code: str
    title: str
    amount: str
    job_id_text: str
    threshold: str
    active: str
    accuracy: str
    visible: str
    status_label: str


def to_lenient_experiment_adjustment_view(item: LenientExperimentAdjustment) -> LenientExperimentAdjustmentView:
    return LenientExperimentAdjustmentView(
        code=item.code,
        title=truncate(item.title, 120),
        amount=format(item.amount, ".2f"),
        job_id_text=item.job_id,
        threshold=format(item.threshold, ".2f"),
        active=f"{item.active}",
        accuracy=format(item.accuracy, ".2f"),
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_lenient_experiment_adjustment_views(
    items: list[LenientExperimentAdjustment],
) -> list[LenientExperimentAdjustmentView]:
    views: list[LenientExperimentAdjustmentView] = []
    for item in items:
        views.append(to_lenient_experiment_adjustment_view(item))
    return views


def sum_lenient_experiment_adjustment_view(view: LenientExperimentAdjustmentView) -> float:
    parsed_amount = float(view.amount)
    parsed_threshold = float(view.threshold)
    parsed_accuracy = float(view.accuracy)
    return parsed_amount + parsed_threshold + parsed_accuracy


@dataclass
class LenientExperimentAdjustmentReport:
    """Totals of lenient experiment adjustments by title."""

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


def build_lenient_experiment_adjustment_report(
    title: str,
    items: list[LenientExperimentAdjustment],
    clock: Clock,
) -> LenientExperimentAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LenientExperimentAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientExperimentAdjustmentManager:
    """Moves lenient experiment adjustments through their life cycle and keeps a journal of what it did."""

    store: LenientExperimentAdjustmentStore
    validator: LenientExperimentAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: LenientExperimentAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient experiment adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientExperimentAdjustmentStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient experiment adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientExperimentAdjustmentStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient experiment adjustment {code} not found")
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


def new_lenient_experiment_adjustment_manager(
    store: LenientExperimentAdjustmentStore,
    clock: Clock,
    flags: Registry,
) -> LenientExperimentAdjustmentManager:
    return LenientExperimentAdjustmentManager(
        store=store,
        validator=default_lenient_experiment_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_experiment_adjustment_engine(flags),
    )


def classify_lenient_experiment_adjustment(score: float) -> str:
    """Names the band a lenient experiment adjustment score falls in."""
    if score < 19.3:
        return "high"
    if score < 25.3:
        return "minimal"
    if score < 25.4:
        return "elevated"
    return "low"


def merge_lenient_experiment_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_lenient_experiment_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-experiment-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
