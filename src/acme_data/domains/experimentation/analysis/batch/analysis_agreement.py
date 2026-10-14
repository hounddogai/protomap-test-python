"""Analysis agreements: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AnalysisAgreementStatus(StrEnum):
    """Where a analysis agreement is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AnalysisAgreement:
    """A analysis agreement. Its code is unique within a tenant."""

    code: str
    label: str
    threshold: float
    watermark: int
    quantity: int
    retries: int
    row_count: int
    freshness_hours: int
    duration_minutes: int
    status: AnalysisAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisAgreementStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AnalysisAgreementStatus) -> bool:
        match self.status:
            case AnalysisAgreementStatus.CREATED:
                return next_ == AnalysisAgreementStatus.VALIDATED or next_ == AnalysisAgreementStatus.RETIRED
            case AnalysisAgreementStatus.VALIDATED:
                return next_ == AnalysisAgreementStatus.RETIRED
            case AnalysisAgreementStatus.PUBLISHED:
                match next_:
                    case AnalysisAgreementStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'analysis agreement'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.freshness_hours) + float(self.retries), 2)

    def copy(self) -> AnalysisAgreement:
        return AnalysisAgreement(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            watermark=self.watermark,
            quantity=self.quantity,
            retries=self.retries,
            row_count=self.row_count,
            freshness_hours=self.freshness_hours,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_analysis_agreement(code: str, label: str) -> AnalysisAgreement:
    """Starts a analysis agreement in status created."""
    return AnalysisAgreement(
        code=code,
        label=label,
        threshold=0.0,
        watermark=0,
        quantity=0,
        retries=0,
        row_count=0,
        freshness_hours=0,
        duration_minutes=0,
        status=AnalysisAgreementStatus.CREATED,
    )


class AnalysisAgreementRule(Protocol):
    """A rule a analysis agreement must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisAgreement) -> list[str]: ...


@dataclass
class AnalysisAgreementLabelLengthRule:
    max_length: int

    def check(self, item: AnalysisAgreement) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisAgreementAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AnalysisAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class AnalysisAgreementCodeLengthRule:
    max_length: int

    def check(self, item: AnalysisAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisAgreementWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: AnalysisAgreement) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class AnalysisAgreementThresholdRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisAgreement) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AnalysisAgreementQuantityRangeRule:
    min: int
    max: int

    def check(self, item: AnalysisAgreement) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class AnalysisAgreementValidator:
    """Runs every rule of a analysis agreement."""

    rules: list[AnalysisAgreementRule]

    def validate(self, item: AnalysisAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_agreement_validator() -> AnalysisAgreementValidator:
    return AnalysisAgreementValidator(
        rules=[AnalysisAgreementLabelLengthRule(max_length=80), AnalysisAgreementAllowedCodeRule(allowed=["adaptive"]), AnalysisAgreementCodeLengthRule(max_length=1000), AnalysisAgreementWatermarkRangeRule(min=255, max=3600), AnalysisAgreementThresholdRangeRule(min=9.4, max=4805.6), AnalysisAgreementQuantityRangeRule(min=32, max=64)],
    )


class AnalysisAgreementStore(Protocol):
    """Keeps analysis agreements by code."""

    def find(self, code: str) -> AnalysisAgreement | None: ...

    def save(self, item: AnalysisAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisAgreement]: ...


@dataclass
class MemoryAnalysisAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisAgreement]
    order: list[str]

    def find(self, code: str) -> AnalysisAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisAgreement) -> None:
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

    def list(self) -> list[AnalysisAgreement]:
        out: list[AnalysisAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_agreement_store() -> AnalysisAgreementStore:
    return MemoryAnalysisAgreementStore(items={}, order=[])


@dataclass
class CachedAnalysisAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisAgreementStore
    entries: dict[str, AnalysisAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisAgreement]:
        return self.inner.list()


def new_cached_analysis_agreement_store(
    inner: MemoryAnalysisAgreementStore,
    ttl: int,
    clock: Clock,
) -> AnalysisAgreementStore:
    return CachedAnalysisAgreementStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisAgreementQuery:
    """Selects analysis agreements. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisAgreement) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisAgreement]) -> list[AnalysisAgreement]:
        matched: list[AnalysisAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_agreements(
    store: AnalysisAgreementStore,
    query: AnalysisAgreementQuery,
) -> list[AnalysisAgreement]:
    return query.apply(store.list())


class AnalysisAgreementStep(Protocol):
    """One step of the analysis agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisAgreement, value: float) -> float: ...


@dataclass
class PercentAnalysisAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AnalysisAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAnalysisAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AnalysisAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredAnalysisAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AnalysisAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingAnalysisAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AnalysisAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AnalysisAgreementEngine:
    """Runs the analysis agreement steps in order and keeps a trace of each."""

    steps: list[AnalysisAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AnalysisAgreement) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[AnalysisAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_analysis_agreement_engine() -> AnalysisAgreementEngine:
    return AnalysisAgreementEngine(
        steps=[PercentAnalysisAgreementAdjuster(percent=18.7), MinimumAnalysisAgreementAdjuster(minimum=49.1), TieredAnalysisAgreementAdjuster(bounds=[5457.0, 6852.0], rates=[0.99, 0.82]), RoundingAnalysisAgreementAdjuster(step=0.25)],
        trace=[],
        floor=0.9,
        ceiling=93712.1,
    )


@dataclass
class AnalysisAgreementView:
    """How screens and exports show a analysis agreement."""

    code: str
    label_text: str
    threshold: str
    watermark_text: str
    quantity: str
    retries: str
    row_count: str
    freshness_hours: str
    duration_minutes: str
    status_label: str


def to_analysis_agreement_view(item: AnalysisAgreement) -> AnalysisAgreementView:
    return AnalysisAgreementView(
        code=truncate(item.code, 40),
        label_text=item.label,
        threshold=format(item.threshold, ".2f"),
        watermark_text=str(item.watermark),
        quantity=str(item.quantity),
        retries=str(item.retries),
        row_count=str(item.row_count),
        freshness_hours=str(item.freshness_hours),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_analysis_agreement_views(items: list[AnalysisAgreement]) -> list[AnalysisAgreementView]:
    views: list[AnalysisAgreementView] = []
    for item in items:
        views.append(to_analysis_agreement_view(item))
    return views


def sum_analysis_agreement_view(view: AnalysisAgreementView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_watermark = int(view.watermark_text)
    parsed_quantity = int(view.quantity)
    return parsed_threshold + float(parsed_watermark) + float(parsed_quantity)


@dataclass
class AnalysisAgreementReport:
    """Totals of analysis agreements by label."""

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


def build_analysis_agreement_report(
    title: str,
    items: list[AnalysisAgreement],
    clock: Clock,
) -> AnalysisAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return AnalysisAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AnalysisAgreementService:
    """Moves analysis agreements through their life cycle and keeps a journal of what it did."""

    store: AnalysisAgreementStore
    validator: AnalysisAgreementValidator
    clock: Clock
    journal: list[str]
    engine: AnalysisAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisAgreementStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisAgreementStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis agreement {code} not found")
        result = self.engine.price(item)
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


def new_analysis_agreement_service(store: AnalysisAgreementStore, clock: Clock) -> AnalysisAgreementService:
    return AnalysisAgreementService(
        store=store,
        validator=default_analysis_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_analysis_agreement_engine(),
    )


def analysis_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def analysis_agreement_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_analysis_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("analysis-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
