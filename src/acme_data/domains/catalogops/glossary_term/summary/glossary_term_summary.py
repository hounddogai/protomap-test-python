"""Glossary term summaries: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.window.legacy_tag_policy_baseline import (
    legacy_tag_policy_baseline_weight,
)
from acme_data.domains.catalogops.tag_policy.window.tag_policy_window import TagPolicyWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlossaryTermSummaryStatus(StrEnum):
    """Where a glossary term summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlossaryTermSummary:
    """One glossary term summary, with what the planners need to act on it."""

    code: str
    title: str
    budget: float
    amount: float
    floor_value: float
    grace_days: int
    checksum: str
    status: GlossaryTermSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermSummaryStatus) -> bool:
        match self.status:
            case GlossaryTermSummaryStatus.OPEN:
                match next_:
                    case GlossaryTermSummaryStatus.REOPENED:
                        return True
                return False
            case GlossaryTermSummaryStatus.IN_REVIEW:
                match next_:
                    case GlossaryTermSummaryStatus.RESOLVED | GlossaryTermSummaryStatus.REOPENED:
                        return True
                return False
            case GlossaryTermSummaryStatus.RESOLVED:
                match next_:
                    case GlossaryTermSummaryStatus.REOPENED | GlossaryTermSummaryStatus.ARCHIVED:
                        return True
                return False
            case GlossaryTermSummaryStatus.REOPENED:
                match next_:
                    case GlossaryTermSummaryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_volume(self) -> float:
        return round(self.amount * float(self.grace_days), 2)

    def copy(self) -> GlossaryTermSummary:
        return GlossaryTermSummary(
            code=self.code,
            title=self.title,
            budget=self.budget,
            amount=self.amount,
            floor_value=self.floor_value,
            grace_days=self.grace_days,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_glossary_term_summary(code: str, title: str) -> GlossaryTermSummary:
    """Starts a glossary term summary in status open."""
    return GlossaryTermSummary(
        code=code,
        title=title,
        budget=0.0,
        amount=0.0,
        floor_value=0.0,
        grace_days=0,
        checksum="",
        status=GlossaryTermSummaryStatus.OPEN,
    )


class GlossaryTermSummaryRule(Protocol):
    """A rule a glossary term summary must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermSummary) -> list[str]: ...


@dataclass
class GlossaryTermSummaryBudgetRangeRule:
    min: float
    max: float

    def check(self, item: GlossaryTermSummary) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlossaryTermSummaryRequiredChecksumRule:
    message: str

    def check(self, item: GlossaryTermSummary) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermSummaryAmountRangeRule:
    min: float
    max: float

    def check(self, item: GlossaryTermSummary) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlossaryTermSummaryValidator:
    """Runs every rule of a glossary term summary."""

    rules: list[GlossaryTermSummaryRule]

    def validate(self, item: GlossaryTermSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlossaryTermSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_summary_validator() -> GlossaryTermSummaryValidator:
    return GlossaryTermSummaryValidator(
        rules=[GlossaryTermSummaryBudgetRangeRule(min=0.9, max=2000.1), GlossaryTermSummaryRequiredChecksumRule(message="glossary term summary needs an entry"), GlossaryTermSummaryAmountRangeRule(min=8.0, max=1132.4)],
    )


class GlossaryTermSummaryStore(Protocol):
    """Keeps glossary term summaries by code."""

    def find(self, code: str) -> GlossaryTermSummary | None: ...

    def save(self, item: GlossaryTermSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermSummary]: ...


@dataclass
class MemoryGlossaryTermSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermSummary]
    order: list[str]

    def find(self, code: str) -> GlossaryTermSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermSummary) -> None:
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

    def list(self) -> list[GlossaryTermSummary]:
        out: list[GlossaryTermSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_summary_store() -> GlossaryTermSummaryStore:
    return MemoryGlossaryTermSummaryStore(items={}, order=[])


@dataclass
class CachedGlossaryTermSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermSummaryStore
    entries: dict[str, GlossaryTermSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermSummary]:
        return self.inner.list()


def new_cached_glossary_term_summary_store(
    inner: MemoryGlossaryTermSummaryStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermSummaryStore:
    return CachedGlossaryTermSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermSummaryQuery:
    """Selects glossary term summaries. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermSummary) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermSummary]) -> list[GlossaryTermSummary]:
        matched: list[GlossaryTermSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_summaries(
    store: GlossaryTermSummaryStore,
    query: GlossaryTermSummaryQuery,
) -> list[GlossaryTermSummary]:
    return query.apply(store.list())


class GlossaryTermSummaryStep(Protocol):
    """One step of the glossary term summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermSummary, value: float) -> float: ...


@dataclass
class PercentGlossaryTermSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlossaryTermSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlossaryTermSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlossaryTermSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapGlossaryTermSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlossaryTermSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlossaryTermSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlossaryTermSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlossaryTermSummaryEngine:
    """Runs the glossary term summary steps in order and keeps a trace of each."""

    steps: list[GlossaryTermSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlossaryTermSummary) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[GlossaryTermSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_glossary_term_summary_engine(flags: Registry) -> GlossaryTermSummaryEngine:
    return GlossaryTermSummaryEngine(
        steps=[PercentGlossaryTermSummaryAdjuster(percent=9.6), RoundingGlossaryTermSummaryAdjuster(step=0.25), CapGlossaryTermSummaryAdjuster(cap=42013.0), FlaggedGlossaryTermSummaryAdjuster(flags=flags, flag="glossary-term-summary-seasonal", percent=1.4)],
        trace=[],
        floor=3.0,
        ceiling=43438.0,
    )


@dataclass
class GlossaryTermSummaryReport:
    """Totals of glossary term summaries by title."""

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


def build_glossary_term_summary_report(
    title: str,
    items: list[GlossaryTermSummary],
    clock: Clock,
) -> GlossaryTermSummaryReport:
    groups: dict[str, list[GlossaryTermSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlossaryTermSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return GlossaryTermSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlossaryTermSummaryWorkflow:
    """Moves glossary term summaries through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermSummaryStore
    validator: GlossaryTermSummaryValidator
    clock: Clock
    journal: list[str]
    engine: GlossaryTermSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermSummaryStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermSummaryStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term summary {code} not found")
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


def new_glossary_term_summary_workflow(
    store: GlossaryTermSummaryStore,
    clock: Clock,
    flags: Registry,
) -> GlossaryTermSummaryWorkflow:
    return GlossaryTermSummaryWorkflow(
        store=store,
        validator=default_glossary_term_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_glossary_term_summary_engine(flags),
    )


def merge_glossary_term_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_glossary_term_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("glossary-term-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def glossary_term_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 82756.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 82756.0:
            break
        spent += amount
        accepted += 1
    return accepted


def glossary_term_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_tag_policy_windows_for_summary(items: list[TagPolicyWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_glossary_term_summaries_from_window(items: list[TagPolicyWindow]) -> list[GlossaryTermSummary]:
    out: list[GlossaryTermSummary] = []
    for item in items:
        derived = new_glossary_term_summary(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_glossary_term_summary(item: GlossaryTermSummary) -> float:
    return legacy_tag_policy_baseline_weight(6, True)
