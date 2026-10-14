"""Default quarantine scores: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.manifests.batched_check_run_proposal import (
    classify_batched_check_run_proposal,
)
from acme_data.domains.quality.check_run.manifests.strict_check_run_estimate import StrictCheckRunEstimate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultQuarantineScoreStatus(StrEnum):
    """Where a default quarantine score is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultQuarantineScore:
    """A default quarantine score. Its code is unique within a tenant."""

    code: str
    label: str
    ratio: float
    bytes_scanned: int
    floor_value: float
    priority: int
    row_count: int
    status: DefaultQuarantineScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultQuarantineScoreStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultQuarantineScoreStatus) -> bool:
        match self.status:
            case DefaultQuarantineScoreStatus.OPEN:
                match next_:
                    case DefaultQuarantineScoreStatus.RESOLVED:
                        return True
                return False
            case DefaultQuarantineScoreStatus.IN_REVIEW:
                match next_:
                    case DefaultQuarantineScoreStatus.RESOLVED | DefaultQuarantineScoreStatus.ARCHIVED:
                        return True
                return False
            case DefaultQuarantineScoreStatus.RESOLVED:
                return next_ == DefaultQuarantineScoreStatus.REOPENED
            case DefaultQuarantineScoreStatus.REOPENED:
                match next_:
                    case DefaultQuarantineScoreStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultQuarantineScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default quarantine score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_exposure(self) -> float:
        return round(self.floor_value * float(self.bytes_scanned), 2)

    def copy(self) -> DefaultQuarantineScore:
        return DefaultQuarantineScore(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            bytes_scanned=self.bytes_scanned,
            floor_value=self.floor_value,
            priority=self.priority,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_quarantine_score(code: str, label: str) -> DefaultQuarantineScore:
    """Starts a default quarantine score in status open."""
    return DefaultQuarantineScore(
        code=code,
        label=label,
        ratio=0.0,
        bytes_scanned=0,
        floor_value=0.0,
        priority=0,
        row_count=0,
        status=DefaultQuarantineScoreStatus.OPEN,
    )


class DefaultQuarantineScoreRule(Protocol):
    """A rule a default quarantine score must pass. Check returns its problems, or none."""

    def check(self, item: DefaultQuarantineScore) -> list[str]: ...


@dataclass
class DefaultQuarantineScorePriorityRangeRule:
    min: int
    max: int

    def check(self, item: DefaultQuarantineScore) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultQuarantineScoreRequiredCodeRule:
    message: str

    def check(self, item: DefaultQuarantineScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultQuarantineScoreAllowedLabelRule:
    allowed: list[str]

    def check(self, item: DefaultQuarantineScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class DefaultQuarantineScoreCodePrefixRule:
    prefix: str

    def check(self, item: DefaultQuarantineScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultQuarantineScoreRatioRangeRule:
    min: float
    max: float

    def check(self, item: DefaultQuarantineScore) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultQuarantineScoreValidator:
    """Runs every rule of a default quarantine score."""

    rules: list[DefaultQuarantineScoreRule]

    def validate(self, item: DefaultQuarantineScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultQuarantineScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultQuarantineScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_quarantine_score_validator() -> DefaultQuarantineScoreValidator:
    return DefaultQuarantineScoreValidator(
        rules=[DefaultQuarantineScorePriorityRangeRule(min=16, max=32), DefaultQuarantineScoreRequiredCodeRule(message="default quarantine score needs a value"), DefaultQuarantineScoreAllowedLabelRule(allowed=["lenient"]), DefaultQuarantineScoreCodePrefixRule(prefix="OPS"), DefaultQuarantineScoreRatioRangeRule(min=5.6, max=4105.1)],
    )


class DefaultQuarantineScoreStore(Protocol):
    """Keeps default quarantine scores by code."""

    def find(self, code: str) -> DefaultQuarantineScore | None: ...

    def save(self, item: DefaultQuarantineScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultQuarantineScore]: ...


@dataclass
class MemoryDefaultQuarantineScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultQuarantineScore]
    order: list[str]

    def find(self, code: str) -> DefaultQuarantineScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultQuarantineScore) -> None:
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

    def list(self) -> list[DefaultQuarantineScore]:
        out: list[DefaultQuarantineScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_quarantine_score_store() -> DefaultQuarantineScoreStore:
    return MemoryDefaultQuarantineScoreStore(items={}, order=[])


@dataclass
class CachedDefaultQuarantineScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultQuarantineScoreStore
    entries: dict[str, DefaultQuarantineScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultQuarantineScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultQuarantineScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultQuarantineScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultQuarantineScore]:
        return self.inner.list()


def new_cached_default_quarantine_score_store(
    inner: MemoryDefaultQuarantineScoreStore,
    ttl: int,
    clock: Clock,
) -> DefaultQuarantineScoreStore:
    return CachedDefaultQuarantineScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultQuarantineScoreQuery:
    """Selects default quarantine scores. Empty fields match all."""

    label: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultQuarantineScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultQuarantineScore]) -> list[DefaultQuarantineScore]:
        matched: list[DefaultQuarantineScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_quarantine_scores(
    store: DefaultQuarantineScoreStore,
    query: DefaultQuarantineScoreQuery,
) -> list[DefaultQuarantineScore]:
    return query.apply(store.list())


@dataclass
class DefaultQuarantineScoreReport:
    """Totals of default quarantine scores by label."""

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


def build_default_quarantine_score_report(
    title: str,
    items: list[DefaultQuarantineScore],
    clock: Clock,
) -> DefaultQuarantineScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DefaultQuarantineScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultQuarantineScoreWorkflow:
    """Moves default quarantine scores through their life cycle and keeps a journal of what it did."""

    store: DefaultQuarantineScoreStore
    validator: DefaultQuarantineScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default quarantine score {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultQuarantineScoreStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default quarantine score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultQuarantineScoreStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_default_quarantine_score_workflow(
    store: DefaultQuarantineScoreStore,
    clock: Clock,
) -> DefaultQuarantineScoreWorkflow:
    return DefaultQuarantineScoreWorkflow(
        store=store,
        validator=default_default_quarantine_score_validator(),
        clock=clock,
        journal=[],
    )


def probe_default_quarantine_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-quarantine-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_default_quarantine_score_code(code: str) -> str:
    """Puts a default quarantine score code in its canonical DQS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DQS-"):
        return clean
    return f"DQS-{clean.replace(' ', '-')}"


def merge_default_quarantine_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_default_quarantine_score(score: float) -> str:
    """Names the band a default quarantine score score falls in."""
    if score < 57.3:
        return "ok"
    if score < 58.8:
        return "elevated"
    if score < 81.4:
        return "watch"
    if score < 88.7:
        return "critical"
    return "low"


def summarize_strict_check_run_estimates_for_score(items: list[StrictCheckRunEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_default_quarantine_scores_from_estimate(
    items: list[StrictCheckRunEstimate],
) -> list[DefaultQuarantineScore]:
    out: list[DefaultQuarantineScore] = []
    for item in items:
        derived = new_default_quarantine_score(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_default_quarantine_score(item: DefaultQuarantineScore) -> str:
    return classify_batched_check_run_proposal(item.adjusted_exposure())
