"""Evaluation variances: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class EvaluationVarianceStatus(StrEnum):
    """Where a evaluation variance is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class EvaluationVariance:
    """One evaluation variance, with what the planners need to act on it."""

    code: str
    title: str
    region: str
    locale: str
    revision: int
    budget: float
    category: str
    status: EvaluationVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationVarianceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: EvaluationVarianceStatus) -> bool:
        match self.status:
            case EvaluationVarianceStatus.NEW:
                match next_:
                    case EvaluationVarianceStatus.RUNNING:
                        return True
                return False
            case EvaluationVarianceStatus.QUEUED:
                match next_:
                    case EvaluationVarianceStatus.FAILED:
                        return True
                return False
            case EvaluationVarianceStatus.RUNNING:
                match next_:
                    case EvaluationVarianceStatus.DONE:
                        return True
                return False
            case EvaluationVarianceStatus.DONE:
                match next_:
                    case EvaluationVarianceStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: EvaluationVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_total(self) -> float:
        return round(float(self.revision) - self.budget, 2)

    def copy(self) -> EvaluationVariance:
        return EvaluationVariance(
            code=self.code,
            title=self.title,
            region=self.region,
            locale=self.locale,
            revision=self.revision,
            budget=self.budget,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_evaluation_variance(code: str, title: str) -> EvaluationVariance:
    """Starts a evaluation variance in status new."""
    return EvaluationVariance(
        code=code,
        title=title,
        region="",
        locale="",
        revision=0,
        budget=0.0,
        category="",
        status=EvaluationVarianceStatus.NEW,
    )


class EvaluationVarianceRule(Protocol):
    """A rule a evaluation variance must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationVariance) -> list[str]: ...


@dataclass
class EvaluationVarianceRequiredTitleRule:
    message: str

    def check(self, item: EvaluationVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationVarianceCodeLengthRule:
    max_length: int

    def check(self, item: EvaluationVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationVarianceRequiredCodeRule:
    message: str

    def check(self, item: EvaluationVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationVarianceRegionLengthRule:
    max_length: int

    def check(self, item: EvaluationVariance) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationVarianceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: EvaluationVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class EvaluationVarianceValidator:
    """Runs every rule of a evaluation variance."""

    rules: list[EvaluationVarianceRule]

    def validate(self, item: EvaluationVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: EvaluationVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_variance_validator() -> EvaluationVarianceValidator:
    return EvaluationVarianceValidator(
        rules=[EvaluationVarianceRequiredTitleRule(message="evaluation variance needs a value"), EvaluationVarianceCodeLengthRule(max_length=255), EvaluationVarianceRequiredCodeRule(message="evaluation variance needs this field"), EvaluationVarianceRegionLengthRule(max_length=1000), EvaluationVarianceAllowedCodeRule(allowed=["primary"])],
    )


class EvaluationVarianceStore(Protocol):
    """Keeps evaluation variances by code."""

    def find(self, code: str) -> EvaluationVariance | None: ...

    def save(self, item: EvaluationVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationVariance]: ...


@dataclass
class MemoryEvaluationVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationVariance]
    order: list[str]

    def find(self, code: str) -> EvaluationVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationVariance) -> None:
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

    def list(self) -> list[EvaluationVariance]:
        out: list[EvaluationVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_variance_store() -> EvaluationVarianceStore:
    return MemoryEvaluationVarianceStore(items={}, order=[])


@dataclass
class CachedEvaluationVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationVarianceStore
    entries: dict[str, EvaluationVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationVariance]:
        return self.inner.list()


def new_cached_evaluation_variance_store(
    inner: MemoryEvaluationVarianceStore,
    ttl: int,
    clock: Clock,
) -> EvaluationVarianceStore:
    return CachedEvaluationVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class EvaluationVarianceQuery:
    """Selects evaluation variances. Empty fields match all."""

    region: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationVariance) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationVariance]) -> list[EvaluationVariance]:
        matched: list[EvaluationVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_variances(
    store: EvaluationVarianceStore,
    query: EvaluationVarianceQuery,
) -> list[EvaluationVariance]:
    return query.apply(store.list())


class EvaluationVarianceFactor(Protocol):
    """One step of the evaluation variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationVariance, value: float) -> float: ...


@dataclass
class MinimumEvaluationVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: EvaluationVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingEvaluationVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: EvaluationVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedEvaluationVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: EvaluationVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class EvaluationVarianceRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: EvaluationVariance, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class PercentEvaluationVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: EvaluationVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredEvaluationVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: EvaluationVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class EvaluationVarianceEngine:
    """Runs the evaluation variance steps in order and keeps a trace of each."""

    steps: list[EvaluationVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: EvaluationVariance) -> float:
        current = item.adjusted_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[EvaluationVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_evaluation_variance_engine(flags: Registry) -> EvaluationVarianceEngine:
    return EvaluationVarianceEngine(
        steps=[MinimumEvaluationVarianceAdjuster(minimum=12.7), RoundingEvaluationVarianceAdjuster(step=0.1), FlaggedEvaluationVarianceAdjuster(flags=flags, flag="evaluation-variance-rolling", percent=3.2), EvaluationVarianceRevisionOffsetAdjuster(weight=1.75), PercentEvaluationVarianceAdjuster(percent=3.4), TieredEvaluationVarianceAdjuster(bounds=[1769.0, 4577.0, 7370.0, 9350.0], rates=[0.89, 0.84, 1.11, 1.16])],
        trace=[],
        floor=0.5,
        ceiling=33450.7,
    )


@dataclass
class EvaluationVarianceReport:
    """Totals of evaluation variances by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_evaluation_variance_report(
    title: str,
    items: list[EvaluationVariance],
    clock: Clock,
) -> EvaluationVarianceReport:
    groups: dict[str, list[EvaluationVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[EvaluationVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return EvaluationVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_evaluation_variance_code(code: str) -> str:
    """Puts a evaluation variance code in its canonical EV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EV-"):
        return clean
    return f"EV-{clean.replace(' ', '-')}"


def merge_evaluation_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
