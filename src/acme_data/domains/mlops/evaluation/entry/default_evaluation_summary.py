"""Default evaluation summaries: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.evaluation_window.regional_evaluation_window import (
    classify_regional_evaluation_window,
)
from acme_data.domains.mlops.evaluation.evaluation_window.tiered_evaluation_cycle import TieredEvaluationCycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultEvaluationSummaryStatus(StrEnum):
    """Where a default evaluation summary is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultEvaluationSummary:
    """A default evaluation summary. Its code is unique within a tenant."""

    code: str
    label: str
    score: float
    retries: int
    attempts: int
    updated_at: int
    status: DefaultEvaluationSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultEvaluationSummaryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultEvaluationSummaryStatus) -> bool:
        match self.status:
            case DefaultEvaluationSummaryStatus.CREATED:
                match next_:
                    case DefaultEvaluationSummaryStatus.PUBLISHED:
                        return True
                return False
            case DefaultEvaluationSummaryStatus.VALIDATED:
                match next_:
                    case DefaultEvaluationSummaryStatus.PUBLISHED | DefaultEvaluationSummaryStatus.RETIRED:
                        return True
                return False
            case DefaultEvaluationSummaryStatus.PUBLISHED:
                match next_:
                    case DefaultEvaluationSummaryStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultEvaluationSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default evaluation summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_load(self) -> float:
        return round(self.score - float(self.attempts), 2)

    def copy(self) -> DefaultEvaluationSummary:
        return DefaultEvaluationSummary(
            code=self.code,
            label=self.label,
            score=self.score,
            retries=self.retries,
            attempts=self.attempts,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_evaluation_summary(code: str, label: str) -> DefaultEvaluationSummary:
    """Starts a default evaluation summary in status created."""
    return DefaultEvaluationSummary(
        code=code,
        label=label,
        score=0.0,
        retries=0,
        attempts=0,
        updated_at=0,
        status=DefaultEvaluationSummaryStatus.CREATED,
    )


class DefaultEvaluationSummaryRule(Protocol):
    """A rule a default evaluation summary must pass. Check returns its problems, or none."""

    def check(self, item: DefaultEvaluationSummary) -> list[str]: ...


@dataclass
class DefaultEvaluationSummaryUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: DefaultEvaluationSummary) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultEvaluationSummaryCodeLengthRule:
    max_length: int

    def check(self, item: DefaultEvaluationSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultEvaluationSummaryRequiredCodeRule:
    message: str

    def check(self, item: DefaultEvaluationSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultEvaluationSummaryAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: DefaultEvaluationSummary) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultEvaluationSummaryValidator:
    """Runs every rule of a default evaluation summary."""

    rules: list[DefaultEvaluationSummaryRule]

    def validate(self, item: DefaultEvaluationSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultEvaluationSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultEvaluationSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_evaluation_summary_validator() -> DefaultEvaluationSummaryValidator:
    return DefaultEvaluationSummaryValidator(
        rules=[DefaultEvaluationSummaryUpdatedAtRangeRule(min=16, max=1000), DefaultEvaluationSummaryCodeLengthRule(max_length=120), DefaultEvaluationSummaryRequiredCodeRule(message="default evaluation summary needs an entry"), DefaultEvaluationSummaryAttemptsRangeRule(min=120, max=3600)],
    )


class DefaultEvaluationSummaryStore(Protocol):
    """Keeps default evaluation summaries by code."""

    def find(self, code: str) -> DefaultEvaluationSummary | None: ...

    def save(self, item: DefaultEvaluationSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultEvaluationSummary]: ...


@dataclass
class MemoryDefaultEvaluationSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultEvaluationSummary]
    order: list[str]

    def find(self, code: str) -> DefaultEvaluationSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultEvaluationSummary) -> None:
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

    def list(self) -> list[DefaultEvaluationSummary]:
        out: list[DefaultEvaluationSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_evaluation_summary_store() -> DefaultEvaluationSummaryStore:
    return MemoryDefaultEvaluationSummaryStore(items={}, order=[])


@dataclass
class CachedDefaultEvaluationSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultEvaluationSummaryStore
    entries: dict[str, DefaultEvaluationSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultEvaluationSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultEvaluationSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultEvaluationSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultEvaluationSummary]:
        return self.inner.list()


def new_cached_default_evaluation_summary_store(
    inner: MemoryDefaultEvaluationSummaryStore,
    ttl: int,
    clock: Clock,
) -> DefaultEvaluationSummaryStore:
    return CachedDefaultEvaluationSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultEvaluationSummaryQuery:
    """Selects default evaluation summaries. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultEvaluationSummary) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultEvaluationSummary]) -> list[DefaultEvaluationSummary]:
        matched: list[DefaultEvaluationSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_evaluation_summaries(
    store: DefaultEvaluationSummaryStore,
    query: DefaultEvaluationSummaryQuery,
) -> list[DefaultEvaluationSummary]:
    return query.apply(store.list())


class DefaultEvaluationSummaryModifier(Protocol):
    """One step of the default evaluation summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultEvaluationSummary, value: float) -> float: ...


@dataclass
class CapDefaultEvaluationSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultEvaluationSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedDefaultEvaluationSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultEvaluationSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultEvaluationSummaryUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: DefaultEvaluationSummary, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class PercentDefaultEvaluationSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultEvaluationSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelDefaultEvaluationSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DefaultEvaluationSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDefaultEvaluationSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultEvaluationSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultEvaluationSummaryEngine:
    """Runs the default evaluation summary steps in order and keeps a trace of each."""

    steps: list[DefaultEvaluationSummaryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultEvaluationSummary) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultEvaluationSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_evaluation_summary_engine(flags: Registry) -> DefaultEvaluationSummaryEngine:
    return DefaultEvaluationSummaryEngine(
        steps=[CapDefaultEvaluationSummaryAdjuster(cap=35040.0), FlaggedDefaultEvaluationSummaryAdjuster(flags=flags, flag="default-evaluation-summary-primary", percent=-4.9), DefaultEvaluationSummaryUpdatedAtOffsetAdjuster(weight=1.39), PercentDefaultEvaluationSummaryAdjuster(percent=-1.2), LabelDefaultEvaluationSummaryAdjuster(factors={"north": 1.12, "central": 1.02}), RoundingDefaultEvaluationSummaryAdjuster(step=0.05)],
        trace=[],
        floor=4.0,
        ceiling=24767.2,
    )


@dataclass
class DefaultEvaluationSummaryView:
    """How screens and exports show a default evaluation summary."""

    code: str
    label_text: str
    score_text: str
    retries: str
    attempts: str
    updated_at: str
    status_label: str


def to_default_evaluation_summary_view(item: DefaultEvaluationSummary) -> DefaultEvaluationSummaryView:
    return DefaultEvaluationSummaryView(
        code=item.code,
        label_text=truncate(item.label, 80),
        score_text=format(item.score, ".2f"),
        retries=str(item.retries),
        attempts=str(item.attempts),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_default_evaluation_summary_views(
    items: list[DefaultEvaluationSummary],
) -> list[DefaultEvaluationSummaryView]:
    views: list[DefaultEvaluationSummaryView] = []
    for item in items:
        views.append(to_default_evaluation_summary_view(item))
    return views


def sum_default_evaluation_summary_view(view: DefaultEvaluationSummaryView) -> float:
    parsed_score = float(view.score_text)
    parsed_retries = int(view.retries)
    parsed_attempts = int(view.attempts)
    return parsed_score + float(parsed_retries) + float(parsed_attempts)


@dataclass
class DefaultEvaluationSummaryReport:
    """Totals of default evaluation summaries by label."""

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


def build_default_evaluation_summary_report(
    title: str,
    items: list[DefaultEvaluationSummary],
    clock: Clock,
) -> DefaultEvaluationSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return DefaultEvaluationSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultEvaluationSummaryWorkflow:
    """Moves default evaluation summaries through their life cycle and keeps a journal of what it did."""

    store: DefaultEvaluationSummaryStore
    validator: DefaultEvaluationSummaryValidator
    clock: Clock
    journal: list[str]
    engine: DefaultEvaluationSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default evaluation summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultEvaluationSummaryStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default evaluation summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultEvaluationSummaryStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default evaluation summary {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_evaluation_summary_workflow(
    store: DefaultEvaluationSummaryStore,
    clock: Clock,
    flags: Registry,
) -> DefaultEvaluationSummaryWorkflow:
    return DefaultEvaluationSummaryWorkflow(
        store=store,
        validator=default_default_evaluation_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_default_evaluation_summary_engine(flags),
    )


def normalize_default_evaluation_summary_code(code: str) -> str:
    """Puts a default evaluation summary code in its canonical DES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DES-"):
        return clean
    return f"DES-{clean.replace(' ', '-')}"


def default_evaluation_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8817.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8817.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_tiered_evaluation_cycles_for_summary(items: list[TieredEvaluationCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_default_evaluation_summaries_from_cycle(
    items: list[TieredEvaluationCycle],
) -> list[DefaultEvaluationSummary]:
    out: list[DefaultEvaluationSummary] = []
    for item in items:
        derived = new_default_evaluation_summary(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def plan_default_evaluation_summary(item: DefaultEvaluationSummary) -> str:
    return classify_regional_evaluation_window(item.net_load())
