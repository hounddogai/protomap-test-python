"""Primary classification policies: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryClassificationPolicyStatus(StrEnum):
    """Where a primary classification policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryClassificationPolicy:
    """The record of a primary classification policy and its current status."""

    code: str
    title: str
    threshold: float
    margin: float
    active: bool
    reviewer: str
    channel: str
    batch_size: int
    revision: int
    pinned: bool
    status: PrimaryClassificationPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryClassificationPolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryClassificationPolicyStatus) -> bool:
        match self.status:
            case PrimaryClassificationPolicyStatus.PLANNED:
                match next_:
                    case PrimaryClassificationPolicyStatus.SCHEDULED | PrimaryClassificationPolicyStatus.IN_PROGRESS:
                        return True
                return False
            case PrimaryClassificationPolicyStatus.SCHEDULED:
                return next_ == PrimaryClassificationPolicyStatus.IN_PROGRESS or next_ == PrimaryClassificationPolicyStatus.COMPLETED
            case PrimaryClassificationPolicyStatus.IN_PROGRESS:
                return next_ == PrimaryClassificationPolicyStatus.COMPLETED or next_ == PrimaryClassificationPolicyStatus.CANCELLED
            case PrimaryClassificationPolicyStatus.COMPLETED:
                return next_ == PrimaryClassificationPolicyStatus.CANCELLED
        return False

    def move_to(self, next_: PrimaryClassificationPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary classification policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_exposure(self) -> float:
        return round(float(self.revision) - self.margin, 2)

    def copy(self) -> PrimaryClassificationPolicy:
        return PrimaryClassificationPolicy(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            margin=self.margin,
            active=self.active,
            reviewer=self.reviewer,
            channel=self.channel,
            batch_size=self.batch_size,
            revision=self.revision,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_primary_classification_policy(code: str, title: str) -> PrimaryClassificationPolicy:
    """Starts a primary classification policy in status planned."""
    return PrimaryClassificationPolicy(
        code=code,
        title=title,
        threshold=0.0,
        margin=0.0,
        active=False,
        reviewer="",
        channel="",
        batch_size=0,
        revision=0,
        pinned=False,
        status=PrimaryClassificationPolicyStatus.PLANNED,
    )


class PrimaryClassificationPolicyRule(Protocol):
    """A rule a primary classification policy must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryClassificationPolicy) -> list[str]: ...


@dataclass
class PrimaryClassificationPolicyMarginRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryClassificationPolicy) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryClassificationPolicyTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryClassificationPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryClassificationPolicyCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryClassificationPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryClassificationPolicyAllowedTitleRule:
    allowed: list[str]

    def check(self, item: PrimaryClassificationPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class PrimaryClassificationPolicyRequiredReviewerRule:
    message: str

    def check(self, item: PrimaryClassificationPolicy) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryClassificationPolicyValidator:
    """Runs every rule of a primary classification policy."""

    rules: list[PrimaryClassificationPolicyRule]

    def validate(self, item: PrimaryClassificationPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryClassificationPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryClassificationPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_classification_policy_validator() -> PrimaryClassificationPolicyValidator:
    return PrimaryClassificationPolicyValidator(
        rules=[PrimaryClassificationPolicyMarginRangeRule(min=6.4, max=3199.8), PrimaryClassificationPolicyTitleLengthRule(max_length=32), PrimaryClassificationPolicyCodePrefixRule(prefix="ACM"), PrimaryClassificationPolicyAllowedTitleRule(allowed=["lenient", "adaptive", "weighted"]), PrimaryClassificationPolicyRequiredReviewerRule(message="primary classification policy needs a value")],
    )


class PrimaryClassificationPolicyStore(Protocol):
    """Keeps primary classification policies by code."""

    def find(self, code: str) -> PrimaryClassificationPolicy | None: ...

    def save(self, item: PrimaryClassificationPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryClassificationPolicy]: ...


@dataclass
class MemoryPrimaryClassificationPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryClassificationPolicy]
    order: list[str]

    def find(self, code: str) -> PrimaryClassificationPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryClassificationPolicy) -> None:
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

    def list(self) -> list[PrimaryClassificationPolicy]:
        out: list[PrimaryClassificationPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_classification_policy_store() -> PrimaryClassificationPolicyStore:
    return MemoryPrimaryClassificationPolicyStore(items={}, order=[])


@dataclass
class CachedPrimaryClassificationPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryClassificationPolicyStore
    entries: dict[str, PrimaryClassificationPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryClassificationPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryClassificationPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryClassificationPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryClassificationPolicy]:
        return self.inner.list()


def new_cached_primary_classification_policy_store(
    inner: MemoryPrimaryClassificationPolicyStore,
    ttl: int,
    clock: Clock,
) -> PrimaryClassificationPolicyStore:
    return CachedPrimaryClassificationPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryClassificationPolicyQuery:
    """Selects primary classification policies. Empty fields match all."""

    channel: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryClassificationPolicy) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryClassificationPolicy]) -> list[PrimaryClassificationPolicy]:
        matched: list[PrimaryClassificationPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_classification_policies(
    store: PrimaryClassificationPolicyStore,
    query: PrimaryClassificationPolicyQuery,
) -> list[PrimaryClassificationPolicy]:
    return query.apply(store.list())


class PrimaryClassificationPolicyAdjuster(Protocol):
    """One step of the primary classification policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryClassificationPolicy, value: float) -> float: ...


@dataclass
class MinimumPrimaryClassificationPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryClassificationPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapPrimaryClassificationPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryClassificationPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPrimaryClassificationPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryClassificationPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryClassificationPolicyThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: PrimaryClassificationPolicy, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class RoundingPrimaryClassificationPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryClassificationPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryClassificationPolicyEngine:
    """Runs the primary classification policy steps in order and keeps a trace of each."""

    steps: list[PrimaryClassificationPolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryClassificationPolicy) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryClassificationPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_classification_policy_engine(flags: Registry) -> PrimaryClassificationPolicyEngine:
    return PrimaryClassificationPolicyEngine(
        steps=[MinimumPrimaryClassificationPolicyAdjuster(minimum=42.9), CapPrimaryClassificationPolicyAdjuster(cap=16072.0), FlaggedPrimaryClassificationPolicyAdjuster(flags=flags, flag="primary-classification-policy-weighted", percent=-8.9), PrimaryClassificationPolicyThresholdOffsetAdjuster(weight=1.71), RoundingPrimaryClassificationPolicyAdjuster(step=0.5)],
        trace=[],
        floor=3.1,
        ceiling=18351.0,
    )


@dataclass
class PrimaryClassificationPolicyReport:
    """Totals of primary classification policies by channel."""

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


def build_primary_classification_policy_report(
    title: str,
    items: list[PrimaryClassificationPolicy],
    clock: Clock,
) -> PrimaryClassificationPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryClassificationPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryClassificationPolicyDesk:
    """Moves primary classification policies through their life cycle and keeps a journal of what it did."""

    store: PrimaryClassificationPolicyStore
    validator: PrimaryClassificationPolicyValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryClassificationPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary classification policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryClassificationPolicyStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary classification policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryClassificationPolicyStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary classification policy {code} not found")
        result = self.engine.evaluate(item)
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


def new_primary_classification_policy_desk(
    store: PrimaryClassificationPolicyStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryClassificationPolicyDesk:
    return PrimaryClassificationPolicyDesk(
        store=store,
        validator=default_primary_classification_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_classification_policy_engine(flags),
    )


def primary_classification_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98008.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98008.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_classification_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_primary_classification_policy(score: float) -> str:
    """Names the band a primary classification policy score falls in."""
    if score < 74.5:
        return "elevated"
    if score < 80.4:
        return "medium"
    return "watch"


def primary_classification_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
