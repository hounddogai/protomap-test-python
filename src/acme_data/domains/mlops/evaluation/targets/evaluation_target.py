"""Evaluation targets: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class EvaluationTargetStatus(StrEnum):
    """Where a evaluation target is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class EvaluationTarget:
    """A evaluation target as the evaluation team keeps it."""

    code: str
    title: str
    budget: float
    batch_size: int
    watermark: int
    job_id: str
    partition: str
    owner_id: str
    status: EvaluationTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationTargetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: EvaluationTargetStatus) -> bool:
        match self.status:
            case EvaluationTargetStatus.DRAFT:
                match next_:
                    case EvaluationTargetStatus.ACTIVE | EvaluationTargetStatus.SUSPENDED:
                        return True
                return False
            case EvaluationTargetStatus.PENDING:
                return next_ == EvaluationTargetStatus.ACTIVE
            case EvaluationTargetStatus.ACTIVE:
                return next_ == EvaluationTargetStatus.SUSPENDED
            case EvaluationTargetStatus.SUSPENDED:
                return next_ == EvaluationTargetStatus.CLOSED
        return False

    def move_to(self, next_: EvaluationTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_value(self) -> float:
        return round(float(self.watermark) + self.budget, 2)

    def copy(self) -> EvaluationTarget:
        return EvaluationTarget(
            code=self.code,
            title=self.title,
            budget=self.budget,
            batch_size=self.batch_size,
            watermark=self.watermark,
            job_id=self.job_id,
            partition=self.partition,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_evaluation_target(code: str, title: str) -> EvaluationTarget:
    """Starts a evaluation target in status draft."""
    return EvaluationTarget(
        code=code,
        title=title,
        budget=0.0,
        batch_size=0,
        watermark=0,
        job_id="",
        partition="",
        owner_id="",
        status=EvaluationTargetStatus.DRAFT,
    )


class EvaluationTargetRule(Protocol):
    """A rule a evaluation target must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationTarget) -> list[str]: ...


@dataclass
class EvaluationTargetJobIdLengthRule:
    max_length: int

    def check(self, item: EvaluationTarget) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationTargetAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: EvaluationTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is inconsistent"]
        return []


@dataclass
class EvaluationTargetBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationTarget) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class EvaluationTargetRequiredTitleRule:
    message: str

    def check(self, item: EvaluationTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationTargetCodePrefixRule:
    prefix: str

    def check(self, item: EvaluationTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class EvaluationTargetWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationTarget) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class EvaluationTargetValidator:
    """Runs every rule of a evaluation target."""

    rules: list[EvaluationTargetRule]

    def validate(self, item: EvaluationTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_target_validator() -> EvaluationTargetValidator:
    return EvaluationTargetValidator(
        rules=[EvaluationTargetJobIdLengthRule(max_length=32), EvaluationTargetAllowedJobIdRule(allowed=["capped", "lenient", "strict"]), EvaluationTargetBatchSizeRangeRule(min=32, max=120), EvaluationTargetRequiredTitleRule(message="evaluation target needs a value"), EvaluationTargetCodePrefixRule(prefix="OPS"), EvaluationTargetWatermarkRangeRule(min=80, max=255)],
    )


class EvaluationTargetStore(Protocol):
    """Keeps evaluation targets by code."""

    def find(self, code: str) -> EvaluationTarget | None: ...

    def save(self, item: EvaluationTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationTarget]: ...


@dataclass
class MemoryEvaluationTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationTarget]
    order: list[str]

    def find(self, code: str) -> EvaluationTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationTarget) -> None:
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

    def list(self) -> list[EvaluationTarget]:
        out: list[EvaluationTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_target_store() -> EvaluationTargetStore:
    return MemoryEvaluationTargetStore(items={}, order=[])


@dataclass
class CachedEvaluationTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationTargetStore
    entries: dict[str, EvaluationTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationTarget]:
        return self.inner.list()


def new_cached_evaluation_target_store(
    inner: MemoryEvaluationTargetStore,
    ttl: int,
    clock: Clock,
) -> EvaluationTargetStore:
    return CachedEvaluationTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class EvaluationTargetQuery:
    """Selects evaluation targets. Empty fields match all."""

    title: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationTarget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationTarget]) -> list[EvaluationTarget]:
        matched: list[EvaluationTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_targets(store: EvaluationTargetStore, query: EvaluationTargetQuery) -> list[EvaluationTarget]:
    return query.apply(store.list())


class EvaluationTargetAdjuster(Protocol):
    """One step of the evaluation target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationTarget, value: float) -> float: ...


@dataclass
class TitleEvaluationTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: EvaluationTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapEvaluationTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: EvaluationTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentEvaluationTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: EvaluationTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumEvaluationTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: EvaluationTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredEvaluationTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: EvaluationTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class EvaluationTargetEngine:
    """Runs the evaluation target steps in order and keeps a trace of each."""

    steps: list[EvaluationTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: EvaluationTarget) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[EvaluationTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_evaluation_target_engine() -> EvaluationTargetEngine:
    return EvaluationTargetEngine(
        steps=[TitleEvaluationTargetAdjuster(factors={"online": 0.99, "retail": 1.21, "west": 0.97}), CapEvaluationTargetAdjuster(cap=11743.0), PercentEvaluationTargetAdjuster(percent=16.2), MinimumEvaluationTargetAdjuster(minimum=26.7), TieredEvaluationTargetAdjuster(bounds=[4899.0, 5575.0, 7645.0, 9835.0], rates=[1.04, 0.87, 1.16, 0.85])],
        trace=[],
        floor=0.6,
        ceiling=55303.2,
    )


@dataclass
class EvaluationTargetReport:
    """Totals of evaluation targets by title."""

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


def build_evaluation_target_report(
    title: str,
    items: list[EvaluationTarget],
    clock: Clock,
) -> EvaluationTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return EvaluationTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_evaluation_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("evaluation-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def evaluation_target_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def evaluation_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_evaluation_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
