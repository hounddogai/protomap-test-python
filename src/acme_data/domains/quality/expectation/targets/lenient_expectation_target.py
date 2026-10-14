"""Lenient expectation targets: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.summary.capped_rule_set_checkpoint import CappedRuleSetCheckpoint
from acme_data.domains.quality.rule_set.summary.scheduled_rule_set_summary import (
    normalize_scheduled_rule_set_summary_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientExpectationTargetStatus(StrEnum):
    """Where a lenient expectation target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientExpectationTarget:
    """One lenient expectation target, with what the planners need to act on it."""

    code: str
    title: str
    reviewer: str
    column: str
    phone: str
    pinned: bool
    channel: str
    rate: float
    tags: list[str]
    status: LenientExpectationTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientExpectationTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientExpectationTargetStatus) -> bool:
        match self.status:
            case LenientExpectationTargetStatus.NEW:
                return next_ == LenientExpectationTargetStatus.FAILED
            case LenientExpectationTargetStatus.QUEUED:
                return next_ == LenientExpectationTargetStatus.FAILED
            case LenientExpectationTargetStatus.RUNNING:
                match next_:
                    case LenientExpectationTargetStatus.DONE:
                        return True
                return False
            case LenientExpectationTargetStatus.DONE:
                match next_:
                    case LenientExpectationTargetStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientExpectationTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient expectation target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient expectation target'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.rate

    def copy(self) -> LenientExpectationTarget:
        return LenientExpectationTarget(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            column=self.column,
            phone=self.phone,
            pinned=self.pinned,
            channel=self.channel,
            rate=self.rate,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_lenient_expectation_target(code: str, title: str) -> LenientExpectationTarget:
    """Starts a lenient expectation target in status new."""
    return LenientExpectationTarget(
        code=code,
        title=title,
        reviewer="",
        column="",
        phone="",
        pinned=False,
        channel="",
        rate=0.0,
        tags=[],
        status=LenientExpectationTargetStatus.NEW,
    )


class LenientExpectationTargetRule(Protocol):
    """A rule a lenient expectation target must pass. Check returns its problems, or none."""

    def check(self, item: LenientExpectationTarget) -> list[str]: ...


@dataclass
class LenientExpectationTargetCodeLengthRule:
    max_length: int

    def check(self, item: LenientExpectationTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientExpectationTargetRequiredTitleRule:
    message: str

    def check(self, item: LenientExpectationTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientExpectationTargetPinnedGuardRule:
    limit: float

    def check(self, item: LenientExpectationTarget) -> list[str]:
        if item.pinned and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while pinned"]
        return []


@dataclass
class LenientExpectationTargetRequiredReviewerRule:
    message: str

    def check(self, item: LenientExpectationTarget) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientExpectationTargetValidator:
    """Runs every rule of a lenient expectation target."""

    rules: list[LenientExpectationTargetRule]

    def validate(self, item: LenientExpectationTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientExpectationTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientExpectationTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_expectation_target_validator() -> LenientExpectationTargetValidator:
    return LenientExpectationTargetValidator(
        rules=[LenientExpectationTargetCodeLengthRule(max_length=86400), LenientExpectationTargetRequiredTitleRule(message="lenient expectation target needs a value"), LenientExpectationTargetPinnedGuardRule(limit=9.7), LenientExpectationTargetRequiredReviewerRule(message="lenient expectation target needs a value")],
    )


class LenientExpectationTargetStore(Protocol):
    """Keeps lenient expectation targets by code."""

    def find(self, code: str) -> LenientExpectationTarget | None: ...

    def save(self, item: LenientExpectationTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientExpectationTarget]: ...


@dataclass
class MemoryLenientExpectationTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientExpectationTarget]
    order: list[str]

    def find(self, code: str) -> LenientExpectationTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientExpectationTarget) -> None:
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

    def list(self) -> list[LenientExpectationTarget]:
        out: list[LenientExpectationTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_expectation_target_store() -> LenientExpectationTargetStore:
    return MemoryLenientExpectationTargetStore(items={}, order=[])


@dataclass
class CachedLenientExpectationTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientExpectationTargetStore
    entries: dict[str, LenientExpectationTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientExpectationTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientExpectationTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientExpectationTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientExpectationTarget]:
        return self.inner.list()


def new_cached_lenient_expectation_target_store(
    inner: MemoryLenientExpectationTargetStore,
    ttl: int,
    clock: Clock,
) -> LenientExpectationTargetStore:
    return CachedLenientExpectationTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientExpectationTargetQuery:
    """Selects lenient expectation targets. Empty fields match all."""

    channel: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientExpectationTarget) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientExpectationTarget]) -> list[LenientExpectationTarget]:
        matched: list[LenientExpectationTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_expectation_targets(
    store: LenientExpectationTargetStore,
    query: LenientExpectationTargetQuery,
) -> list[LenientExpectationTarget]:
    return query.apply(store.list())


class LenientExpectationTargetModifier(Protocol):
    """One step of the lenient expectation target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientExpectationTarget, value: float) -> float: ...


@dataclass
class MinimumLenientExpectationTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientExpectationTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLenientExpectationTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientExpectationTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelLenientExpectationTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: LenientExpectationTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientExpectationTargetEngine:
    """Runs the lenient expectation target steps in order and keeps a trace of each."""

    steps: list[LenientExpectationTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientExpectationTarget) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientExpectationTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_expectation_target_engine() -> LenientExpectationTargetEngine:
    return LenientExpectationTargetEngine(
        steps=[MinimumLenientExpectationTargetAdjuster(minimum=42.1), CapLenientExpectationTargetAdjuster(cap=4046.0), ChannelLenientExpectationTargetAdjuster(factors={"east": 0.91, "north": 1.05})],
        trace=[],
        floor=0.6,
        ceiling=43269.6,
    )


@dataclass
class LenientExpectationTargetView:
    """How screens and exports show a lenient expectation target."""

    code: str
    title: str
    reviewer_text: str
    column_text: str
    phone: str
    pinned: str
    channel_text: str
    rate: str
    status_label: str


def to_lenient_expectation_target_view(item: LenientExpectationTarget) -> LenientExpectationTargetView:
    return LenientExpectationTargetView(
        code=item.code,
        title=truncate(item.title, 64),
        reviewer_text=item.reviewer,
        column_text=truncate(item.column, 64),
        phone=item.phone,
        pinned=f"{item.pinned}",
        channel_text=truncate(item.channel, 80),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_expectation_target_views(
    items: list[LenientExpectationTarget],
) -> list[LenientExpectationTargetView]:
    views: list[LenientExpectationTargetView] = []
    for item in items:
        views.append(to_lenient_expectation_target_view(item))
    return views


def sum_lenient_expectation_target_view(view: LenientExpectationTargetView) -> float:
    parsed_rate = float(view.rate)
    return parsed_rate


@dataclass
class LenientExpectationTargetReport:
    """Totals of lenient expectation targets by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_lenient_expectation_target_report(
    title: str,
    items: list[LenientExpectationTarget],
    clock: Clock,
) -> LenientExpectationTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return LenientExpectationTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientExpectationTargetService:
    """Moves lenient expectation targets through their life cycle and keeps a journal of what it did."""

    store: LenientExpectationTargetStore
    validator: LenientExpectationTargetValidator
    clock: Clock
    journal: list[str]
    engine: LenientExpectationTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient expectation target {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientExpectationTargetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient expectation target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientExpectationTargetStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient expectation target {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_lenient_expectation_target_service(
    store: LenientExpectationTargetStore,
    clock: Clock,
) -> LenientExpectationTargetService:
    return LenientExpectationTargetService(
        store=store,
        validator=default_lenient_expectation_target_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_expectation_target_engine(),
    )


def normalize_lenient_expectation_target_code(code: str) -> str:
    """Puts a lenient expectation target code in its canonical LET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LET-"):
        return clean
    return f"LET-{clean.replace(' ', '-')}"


def lenient_expectation_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_expectation_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9774.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9774.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_lenient_expectation_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-expectation-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_capped_rule_set_checkpoints_for_target(items: list[CappedRuleSetCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_lenient_expectation_targets_from_checkpoint(
    items: list[CappedRuleSetCheckpoint],
) -> list[LenientExpectationTarget]:
    out: list[LenientExpectationTarget] = []
    for item in items:
        derived = new_lenient_expectation_target(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_lenient_expectation_target(item: LenientExpectationTarget) -> str:
    return normalize_scheduled_rule_set_summary_code(item.code)
