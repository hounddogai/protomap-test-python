"""Strict schema drafts: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.audit.dead_letter_audit import dead_letter_audit_weight
from acme_data.domains.streaming.dead_letter.audit.seasonal_dead_letter_request import SeasonalDeadLetterRequest
from acme_data.domains.streaming.topic.ledger.seasonal_topic_plan import SeasonalTopicPlan
from acme_data.domains.streaming.topic.ledger.topic_ledger import topic_ledger_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictSchemaDraftStatus(StrEnum):
    """Where a strict schema draft is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictSchemaDraft:
    """The record of a strict schema draft and its current status."""

    code: str
    name: str
    window_days: int
    checksum: str
    feature_name: str
    dataset_id: str
    sample_rate: float
    ratio: float
    unit: str
    owner_id: str
    status: StrictSchemaDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictSchemaDraftStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictSchemaDraftStatus) -> bool:
        match self.status:
            case StrictSchemaDraftStatus.PLANNED:
                match next_:
                    case StrictSchemaDraftStatus.COMPLETED:
                        return True
                return False
            case StrictSchemaDraftStatus.SCHEDULED:
                match next_:
                    case StrictSchemaDraftStatus.COMPLETED:
                        return True
                return False
            case StrictSchemaDraftStatus.IN_PROGRESS:
                match next_:
                    case StrictSchemaDraftStatus.COMPLETED | StrictSchemaDraftStatus.CANCELLED:
                        return True
                return False
            case StrictSchemaDraftStatus.COMPLETED:
                match next_:
                    case StrictSchemaDraftStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictSchemaDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict schema draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict schema draft'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.ratio - float(self.window_days), 2)

    def copy(self) -> StrictSchemaDraft:
        return StrictSchemaDraft(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            checksum=self.checksum,
            feature_name=self.feature_name,
            dataset_id=self.dataset_id,
            sample_rate=self.sample_rate,
            ratio=self.ratio,
            unit=self.unit,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_strict_schema_draft(code: str, name: str) -> StrictSchemaDraft:
    """Starts a strict schema draft in status planned."""
    return StrictSchemaDraft(
        code=code,
        name=name,
        window_days=0,
        checksum="",
        feature_name="",
        dataset_id="",
        sample_rate=0.0,
        ratio=0.0,
        unit="",
        owner_id="",
        status=StrictSchemaDraftStatus.PLANNED,
    )


class StrictSchemaDraftRule(Protocol):
    """A rule a strict schema draft must pass. Check returns its problems, or none."""

    def check(self, item: StrictSchemaDraft) -> list[str]: ...


@dataclass
class StrictSchemaDraftCodePrefixRule:
    prefix: str

    def check(self, item: StrictSchemaDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictSchemaDraftCodeLengthRule:
    max_length: int

    def check(self, item: StrictSchemaDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictSchemaDraftSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: StrictSchemaDraft) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictSchemaDraftValidator:
    """Runs every rule of a strict schema draft."""

    rules: list[StrictSchemaDraftRule]

    def validate(self, item: StrictSchemaDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictSchemaDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictSchemaDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_schema_draft_validator() -> StrictSchemaDraftValidator:
    return StrictSchemaDraftValidator(
        rules=[StrictSchemaDraftCodePrefixRule(prefix="X"), StrictSchemaDraftCodeLengthRule(max_length=86400), StrictSchemaDraftSampleRateRangeRule(min=3.4, max=1432.9)],
    )


class StrictSchemaDraftStore(Protocol):
    """Keeps strict schema drafts by code."""

    def find(self, code: str) -> StrictSchemaDraft | None: ...

    def save(self, item: StrictSchemaDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictSchemaDraft]: ...


@dataclass
class MemoryStrictSchemaDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictSchemaDraft]
    order: list[str]

    def find(self, code: str) -> StrictSchemaDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictSchemaDraft) -> None:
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

    def list(self) -> list[StrictSchemaDraft]:
        out: list[StrictSchemaDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_schema_draft_store() -> StrictSchemaDraftStore:
    return MemoryStrictSchemaDraftStore(items={}, order=[])


@dataclass
class CachedStrictSchemaDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictSchemaDraftStore
    entries: dict[str, StrictSchemaDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictSchemaDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictSchemaDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictSchemaDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictSchemaDraft]:
        return self.inner.list()


def new_cached_strict_schema_draft_store(
    inner: MemoryStrictSchemaDraftStore,
    ttl: int,
    clock: Clock,
) -> StrictSchemaDraftStore:
    return CachedStrictSchemaDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StrictSchemaDraftQuery:
    """Selects strict schema drafts. Empty fields match all."""

    unit: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictSchemaDraft) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictSchemaDraft]) -> list[StrictSchemaDraft]:
        matched: list[StrictSchemaDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_schema_drafts(
    store: StrictSchemaDraftStore,
    query: StrictSchemaDraftQuery,
) -> list[StrictSchemaDraft]:
    return query.apply(store.list())


class StrictSchemaDraftFactor(Protocol):
    """One step of the strict schema draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictSchemaDraft, value: float) -> float: ...


@dataclass
class MinimumStrictSchemaDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictSchemaDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentStrictSchemaDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictSchemaDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStrictSchemaDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictSchemaDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedStrictSchemaDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictSchemaDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictSchemaDraftEngine:
    """Runs the strict schema draft steps in order and keeps a trace of each."""

    steps: list[StrictSchemaDraftFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictSchemaDraft) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[StrictSchemaDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_schema_draft_engine(flags: Registry) -> StrictSchemaDraftEngine:
    return StrictSchemaDraftEngine(
        steps=[MinimumStrictSchemaDraftAdjuster(minimum=46.4), PercentStrictSchemaDraftAdjuster(percent=19.2), RoundingStrictSchemaDraftAdjuster(step=0.1), FlaggedStrictSchemaDraftAdjuster(flags=flags, flag="strict-schema-draft-seasonal", percent=4.4)],
        trace=[],
        floor=0.8,
        ceiling=4065.8,
    )


@dataclass
class StrictSchemaDraftReport:
    """Totals of strict schema drafts by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_strict_schema_draft_report(
    title: str,
    items: list[StrictSchemaDraft],
    clock: Clock,
) -> StrictSchemaDraftReport:
    groups: dict[str, list[StrictSchemaDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictSchemaDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return StrictSchemaDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictSchemaDraftService:
    """Moves strict schema drafts through their life cycle and keeps a journal of what it did."""

    store: StrictSchemaDraftStore
    validator: StrictSchemaDraftValidator
    clock: Clock
    journal: list[str]
    engine: StrictSchemaDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict schema draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictSchemaDraftStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict schema draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictSchemaDraftStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict schema draft {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_strict_schema_draft_service(
    store: StrictSchemaDraftStore,
    clock: Clock,
    flags: Registry,
) -> StrictSchemaDraftService:
    return StrictSchemaDraftService(
        store=store,
        validator=default_strict_schema_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_schema_draft_engine(flags),
    )


def strict_schema_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.14
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_strict_schema_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_schema_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56368.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56368.0:
            break
        spent += amount
        accepted += 1
    return accepted


def strict_schema_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_seasonal_dead_letter_requests_for_draft(items: list[SeasonalDeadLetterRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_strict_schema_drafts_from_request(items: list[SeasonalDeadLetterRequest]) -> list[StrictSchemaDraft]:
    out: list[StrictSchemaDraft] = []
    for item in items:
        derived = new_strict_schema_draft(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_strict_schema_draft(item: StrictSchemaDraft) -> float:
    return dead_letter_audit_weight(4, True)


def summarize_seasonal_topic_plans_for_draft(items: list[SeasonalTopicPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_strict_schema_drafts_from_plan(items: list[SeasonalTopicPlan]) -> list[StrictSchemaDraft]:
    out: list[StrictSchemaDraft] = []
    for item in items:
        derived = new_strict_schema_draft(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def balance_strict_schema_draft(item: StrictSchemaDraft) -> str:
    return topic_ledger_bucket(item.effective_exposure())
