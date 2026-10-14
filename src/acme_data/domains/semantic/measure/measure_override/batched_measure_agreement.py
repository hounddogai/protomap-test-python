"""Batched measure agreements: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedMeasureAgreementStatus(StrEnum):
    """Where a batched measure agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedMeasureAgreement:
    """A batched measure agreement as the measure team keeps it."""

    code: str
    name: str
    row_count: int
    timezone: str
    locale: str
    revision: int
    threshold: float
    score: float
    ratio: float
    maximum: float
    channel: str
    status: BatchedMeasureAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedMeasureAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedMeasureAgreementStatus) -> bool:
        match self.status:
            case BatchedMeasureAgreementStatus.OPEN:
                return next_ == BatchedMeasureAgreementStatus.IN_REVIEW or next_ == BatchedMeasureAgreementStatus.ARCHIVED
            case BatchedMeasureAgreementStatus.IN_REVIEW:
                return next_ == BatchedMeasureAgreementStatus.RESOLVED or next_ == BatchedMeasureAgreementStatus.ARCHIVED
            case BatchedMeasureAgreementStatus.RESOLVED:
                return next_ == BatchedMeasureAgreementStatus.REOPENED or next_ == BatchedMeasureAgreementStatus.ARCHIVED
            case BatchedMeasureAgreementStatus.REOPENED:
                match next_:
                    case BatchedMeasureAgreementStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedMeasureAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched measure agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_value(self) -> float:
        return round(float(self.row_count) + self.ratio, 2)

    def copy(self) -> BatchedMeasureAgreement:
        return BatchedMeasureAgreement(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            timezone=self.timezone,
            locale=self.locale,
            revision=self.revision,
            threshold=self.threshold,
            score=self.score,
            ratio=self.ratio,
            maximum=self.maximum,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_batched_measure_agreement(code: str, name: str) -> BatchedMeasureAgreement:
    """Starts a batched measure agreement in status open."""
    return BatchedMeasureAgreement(
        code=code,
        name=name,
        row_count=0,
        timezone="",
        locale="",
        revision=0,
        threshold=0.0,
        score=0.0,
        ratio=0.0,
        maximum=0.0,
        channel="",
        status=BatchedMeasureAgreementStatus.OPEN,
    )


class BatchedMeasureAgreementRule(Protocol):
    """A rule a batched measure agreement must pass. Check returns its problems, or none."""

    def check(self, item: BatchedMeasureAgreement) -> list[str]: ...


@dataclass
class BatchedMeasureAgreementRequiredNameRule:
    message: str

    def check(self, item: BatchedMeasureAgreement) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedMeasureAgreementRequiredLocaleRule:
    message: str

    def check(self, item: BatchedMeasureAgreement) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedMeasureAgreementNameLengthRule:
    max_length: int

    def check(self, item: BatchedMeasureAgreement) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedMeasureAgreementAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: BatchedMeasureAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is missing"]
        return []


@dataclass
class BatchedMeasureAgreementValidator:
    """Runs every rule of a batched measure agreement."""

    rules: list[BatchedMeasureAgreementRule]

    def validate(self, item: BatchedMeasureAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedMeasureAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedMeasureAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_measure_agreement_validator() -> BatchedMeasureAgreementValidator:
    return BatchedMeasureAgreementValidator(
        rules=[BatchedMeasureAgreementRequiredNameRule(message="batched measure agreement needs this field"), BatchedMeasureAgreementRequiredLocaleRule(message="batched measure agreement needs an entry"), BatchedMeasureAgreementNameLengthRule(max_length=16), BatchedMeasureAgreementAllowedTimezoneRule(allowed=["tiered", "strict", "batched"])],
    )


class BatchedMeasureAgreementStore(Protocol):
    """Keeps batched measure agreements by code."""

    def find(self, code: str) -> BatchedMeasureAgreement | None: ...

    def save(self, item: BatchedMeasureAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedMeasureAgreement]: ...


@dataclass
class MemoryBatchedMeasureAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedMeasureAgreement]
    order: list[str]

    def find(self, code: str) -> BatchedMeasureAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedMeasureAgreement) -> None:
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

    def list(self) -> list[BatchedMeasureAgreement]:
        out: list[BatchedMeasureAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_measure_agreement_store() -> BatchedMeasureAgreementStore:
    return MemoryBatchedMeasureAgreementStore(items={}, order=[])


@dataclass
class CachedBatchedMeasureAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedMeasureAgreementStore
    entries: dict[str, BatchedMeasureAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedMeasureAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedMeasureAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedMeasureAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedMeasureAgreement]:
        return self.inner.list()


def new_cached_batched_measure_agreement_store(
    inner: MemoryBatchedMeasureAgreementStore,
    ttl: int,
    clock: Clock,
) -> BatchedMeasureAgreementStore:
    return CachedBatchedMeasureAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedMeasureAgreementQuery:
    """Selects batched measure agreements. Empty fields match all."""

    locale: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedMeasureAgreement) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedMeasureAgreement]) -> list[BatchedMeasureAgreement]:
        matched: list[BatchedMeasureAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_measure_agreements(
    store: BatchedMeasureAgreementStore,
    query: BatchedMeasureAgreementQuery,
) -> list[BatchedMeasureAgreement]:
    return query.apply(store.list())


class BatchedMeasureAgreementStep(Protocol):
    """One step of the batched measure agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedMeasureAgreement, value: float) -> float: ...


@dataclass
class CapBatchedMeasureAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedMeasureAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedBatchedMeasureAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedMeasureAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedMeasureAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedMeasureAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentBatchedMeasureAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedMeasureAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedMeasureAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedMeasureAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedMeasureAgreementEngine:
    """Runs the batched measure agreement steps in order and keeps a trace of each."""

    steps: list[BatchedMeasureAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedMeasureAgreement) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedMeasureAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_measure_agreement_engine(flags: Registry) -> BatchedMeasureAgreementEngine:
    return BatchedMeasureAgreementEngine(
        steps=[CapBatchedMeasureAgreementAdjuster(cap=18682.0), FlaggedBatchedMeasureAgreementAdjuster(flags=flags, flag="batched-measure-agreement-tiered", percent=-3.5), RoundingBatchedMeasureAgreementAdjuster(step=0.5), PercentBatchedMeasureAgreementAdjuster(percent=24.3), TieredBatchedMeasureAgreementAdjuster(bounds=[2141.0, 3660.0, 7081.0], rates=[0.96, 1.16, 1.2])],
        trace=[],
        floor=1.8,
        ceiling=79645.1,
    )


@dataclass
class BatchedMeasureAgreementView:
    """How screens and exports show a batched measure agreement."""

    code: str
    name: str
    row_count_text: str
    timezone: str
    locale: str
    revision_text: str
    threshold: str
    score: str
    ratio: str
    maximum_text: str
    channel: str
    status_label: str


def to_batched_measure_agreement_view(item: BatchedMeasureAgreement) -> BatchedMeasureAgreementView:
    return BatchedMeasureAgreementView(
        code=truncate(item.code, 120),
        name=truncate(item.name, 64),
        row_count_text=str(item.row_count),
        timezone=item.timezone,
        locale=truncate(item.locale, 40),
        revision_text=str(item.revision),
        threshold=format(item.threshold, ".2f"),
        score=format(item.score, ".2f"),
        ratio=format(item.ratio, ".2f"),
        maximum_text=format(item.maximum, ".2f"),
        channel=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_batched_measure_agreement_views(items: list[BatchedMeasureAgreement]) -> list[BatchedMeasureAgreementView]:
    views: list[BatchedMeasureAgreementView] = []
    for item in items:
        views.append(to_batched_measure_agreement_view(item))
    return views


def sum_batched_measure_agreement_view(view: BatchedMeasureAgreementView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_revision = int(view.revision_text)
    parsed_threshold = float(view.threshold)
    return float(parsed_row_count) + float(parsed_revision) + parsed_threshold


@dataclass
class BatchedMeasureAgreementWorkflow:
    """Moves batched measure agreements through their life cycle and keeps a journal of what it did."""

    store: BatchedMeasureAgreementStore
    validator: BatchedMeasureAgreementValidator
    clock: Clock
    journal: list[str]
    engine: BatchedMeasureAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched measure agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedMeasureAgreementStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched measure agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedMeasureAgreementStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched measure agreement {code} not found")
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


def new_batched_measure_agreement_workflow(
    store: BatchedMeasureAgreementStore,
    clock: Clock,
    flags: Registry,
) -> BatchedMeasureAgreementWorkflow:
    return BatchedMeasureAgreementWorkflow(
        store=store,
        validator=default_batched_measure_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_measure_agreement_engine(flags),
    )


def normalize_batched_measure_agreement_code(code: str) -> str:
    """Puts a batched measure agreement code in its canonical BMA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BMA-"):
        return clean
    return f"BMA-{clean.replace(' ', '-')}"


def probe_batched_measure_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-measure-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
