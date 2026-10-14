"""Batched tag policy entries: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.preference.glossary_term_preference import GlossaryTermPreference
from acme_data.domains.catalogops.glossary_term.preference.pending_glossary_term_score import (
    pending_glossary_term_score_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedTagPolicyEntryStatus(StrEnum):
    """Where a batched tag policy entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedTagPolicyEntry:
    """A batched tag policy entry. Its code is unique within a tenant."""

    code: str
    label: str
    ratio: float
    model_id: str
    maximum: float
    status: BatchedTagPolicyEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedTagPolicyEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedTagPolicyEntryStatus) -> bool:
        match self.status:
            case BatchedTagPolicyEntryStatus.OPEN:
                return next_ == BatchedTagPolicyEntryStatus.IN_REVIEW
            case BatchedTagPolicyEntryStatus.IN_REVIEW:
                match next_:
                    case BatchedTagPolicyEntryStatus.RESOLVED | BatchedTagPolicyEntryStatus.ARCHIVED:
                        return True
                return False
            case BatchedTagPolicyEntryStatus.RESOLVED:
                return next_ == BatchedTagPolicyEntryStatus.REOPENED or next_ == BatchedTagPolicyEntryStatus.ARCHIVED
            case BatchedTagPolicyEntryStatus.REOPENED:
                match next_:
                    case BatchedTagPolicyEntryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedTagPolicyEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched tag policy entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'batched tag policy entry'} {self.code}"

    def net_load(self) -> float:
        return round(self.ratio - self.maximum, 2)

    def copy(self) -> BatchedTagPolicyEntry:
        return BatchedTagPolicyEntry(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            model_id=self.model_id,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_tag_policy_entry(code: str, label: str) -> BatchedTagPolicyEntry:
    """Starts a batched tag policy entry in status open."""
    return BatchedTagPolicyEntry(
        code=code,
        label=label,
        ratio=0.0,
        model_id="",
        maximum=0.0,
        status=BatchedTagPolicyEntryStatus.OPEN,
    )


class BatchedTagPolicyEntryRule(Protocol):
    """A rule a batched tag policy entry must pass. Check returns its problems, or none."""

    def check(self, item: BatchedTagPolicyEntry) -> list[str]: ...


@dataclass
class BatchedTagPolicyEntryMaximumRangeRule:
    min: float
    max: float

    def check(self, item: BatchedTagPolicyEntry) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class BatchedTagPolicyEntryRequiredModelIdRule:
    message: str

    def check(self, item: BatchedTagPolicyEntry) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedTagPolicyEntryAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: BatchedTagPolicyEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is blocked"]
        return []


@dataclass
class BatchedTagPolicyEntryRatioRangeRule:
    min: float
    max: float

    def check(self, item: BatchedTagPolicyEntry) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedTagPolicyEntryRequiredLabelRule:
    message: str

    def check(self, item: BatchedTagPolicyEntry) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedTagPolicyEntryCodeLengthRule:
    max_length: int

    def check(self, item: BatchedTagPolicyEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedTagPolicyEntryValidator:
    """Runs every rule of a batched tag policy entry."""

    rules: list[BatchedTagPolicyEntryRule]

    def validate(self, item: BatchedTagPolicyEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedTagPolicyEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedTagPolicyEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_tag_policy_entry_validator() -> BatchedTagPolicyEntryValidator:
    return BatchedTagPolicyEntryValidator(
        rules=[BatchedTagPolicyEntryMaximumRangeRule(min=5.7, max=1952.5), BatchedTagPolicyEntryRequiredModelIdRule(message="batched tag policy entry needs this field"), BatchedTagPolicyEntryAllowedModelIdRule(allowed=["manual", "primary", "adaptive"]), BatchedTagPolicyEntryRatioRangeRule(min=5.9, max=1993.5), BatchedTagPolicyEntryRequiredLabelRule(message="batched tag policy entry needs a value"), BatchedTagPolicyEntryCodeLengthRule(max_length=1000)],
    )


class BatchedTagPolicyEntryStore(Protocol):
    """Keeps batched tag policy entries by code."""

    def find(self, code: str) -> BatchedTagPolicyEntry | None: ...

    def save(self, item: BatchedTagPolicyEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedTagPolicyEntry]: ...


@dataclass
class MemoryBatchedTagPolicyEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedTagPolicyEntry]
    order: list[str]

    def find(self, code: str) -> BatchedTagPolicyEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedTagPolicyEntry) -> None:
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

    def list(self) -> list[BatchedTagPolicyEntry]:
        out: list[BatchedTagPolicyEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_tag_policy_entry_store() -> BatchedTagPolicyEntryStore:
    return MemoryBatchedTagPolicyEntryStore(items={}, order=[])


@dataclass
class CachedBatchedTagPolicyEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedTagPolicyEntryStore
    entries: dict[str, BatchedTagPolicyEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedTagPolicyEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedTagPolicyEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedTagPolicyEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedTagPolicyEntry]:
        return self.inner.list()


def new_cached_batched_tag_policy_entry_store(
    inner: MemoryBatchedTagPolicyEntryStore,
    ttl: int,
    clock: Clock,
) -> BatchedTagPolicyEntryStore:
    return CachedBatchedTagPolicyEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedTagPolicyEntryQuery:
    """Selects batched tag policy entries. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedTagPolicyEntry) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedTagPolicyEntry]) -> list[BatchedTagPolicyEntry]:
        matched: list[BatchedTagPolicyEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_tag_policy_entries(
    store: BatchedTagPolicyEntryStore,
    query: BatchedTagPolicyEntryQuery,
) -> list[BatchedTagPolicyEntry]:
    return query.apply(store.list())


class BatchedTagPolicyEntryFactor(Protocol):
    """One step of the batched tag policy entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedTagPolicyEntry, value: float) -> float: ...


@dataclass
class RoundingBatchedTagPolicyEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedTagPolicyEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedTagPolicyEntryRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: BatchedTagPolicyEntry, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class PercentBatchedTagPolicyEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedTagPolicyEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBatchedTagPolicyEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedTagPolicyEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedTagPolicyEntryEngine:
    """Runs the batched tag policy entry steps in order and keeps a trace of each."""

    steps: list[BatchedTagPolicyEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedTagPolicyEntry) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[BatchedTagPolicyEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_tag_policy_entry_engine() -> BatchedTagPolicyEntryEngine:
    return BatchedTagPolicyEntryEngine(
        steps=[RoundingBatchedTagPolicyEntryAdjuster(step=0.25), BatchedTagPolicyEntryRatioOffsetAdjuster(weight=0.2), PercentBatchedTagPolicyEntryAdjuster(percent=-14.0), CapBatchedTagPolicyEntryAdjuster(cap=35656.0)],
        trace=[],
        floor=2.4,
        ceiling=95140.4,
    )


@dataclass
class BatchedTagPolicyEntryView:
    """How screens and exports show a batched tag policy entry."""

    code_text: str
    label: str
    ratio_text: str
    model_id: str
    maximum_text: str
    status_label: str


def to_batched_tag_policy_entry_view(item: BatchedTagPolicyEntry) -> BatchedTagPolicyEntryView:
    return BatchedTagPolicyEntryView(
        code_text=item.code,
        label=item.label,
        ratio_text=format(item.ratio, ".2f"),
        model_id=item.model_id,
        maximum_text=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_tag_policy_entry_views(items: list[BatchedTagPolicyEntry]) -> list[BatchedTagPolicyEntryView]:
    views: list[BatchedTagPolicyEntryView] = []
    for item in items:
        views.append(to_batched_tag_policy_entry_view(item))
    return views


def sum_batched_tag_policy_entry_view(view: BatchedTagPolicyEntryView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_maximum = float(view.maximum_text)
    return parsed_ratio + parsed_maximum


def batched_tag_policy_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20540.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20540.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_batched_tag_policy_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_batched_tag_policy_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-tag-policy-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_glossary_term_preferences_for_entry(items: list[GlossaryTermPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_batched_tag_policy_entries_from_preference(
    items: list[GlossaryTermPreference],
) -> list[BatchedTagPolicyEntry]:
    out: list[BatchedTagPolicyEntry] = []
    for item in items:
        derived = new_batched_tag_policy_entry(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_batched_tag_policy_entry(item: BatchedTagPolicyEntry) -> float:
    return pending_glossary_term_score_weight(1, True)
