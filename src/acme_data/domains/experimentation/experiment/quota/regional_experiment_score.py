"""Regional experiment scores: the record, its validation rules, stores, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.rule.fallback_analysis_estimate import (
    normalize_fallback_analysis_estimate_code,
)
from acme_data.domains.experimentation.analysis.rule.fallback_analysis_threshold import FallbackAnalysisThreshold
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalExperimentScoreStatus(StrEnum):
    """Where a regional experiment score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalExperimentScore:
    """A regional experiment score. Its code is unique within a tenant."""

    code: str
    title: str
    updated_at: int
    ceiling: float
    contact_email: str
    partition: str
    approved: bool
    amount: float
    status: RegionalExperimentScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalExperimentScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalExperimentScoreStatus) -> bool:
        match self.status:
            case RegionalExperimentScoreStatus.IDLE:
                match next_:
                    case RegionalExperimentScoreStatus.WARMING | RegionalExperimentScoreStatus.DRAINING:
                        return True
                return False
            case RegionalExperimentScoreStatus.WARMING:
                return next_ == RegionalExperimentScoreStatus.READY or next_ == RegionalExperimentScoreStatus.STOPPED
            case RegionalExperimentScoreStatus.READY:
                match next_:
                    case RegionalExperimentScoreStatus.STOPPED:
                        return True
                return False
            case RegionalExperimentScoreStatus.DRAINING:
                match next_:
                    case RegionalExperimentScoreStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalExperimentScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional experiment score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'regional experiment score'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.updated_at) - self.amount, 2)

    def copy(self) -> RegionalExperimentScore:
        return RegionalExperimentScore(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            ceiling=self.ceiling,
            contact_email=self.contact_email,
            partition=self.partition,
            approved=self.approved,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_experiment_score(code: str, title: str) -> RegionalExperimentScore:
    """Starts a regional experiment score in status idle."""
    return RegionalExperimentScore(
        code=code,
        title=title,
        updated_at=0,
        ceiling=0.0,
        contact_email="",
        partition="",
        approved=False,
        amount=0.0,
        status=RegionalExperimentScoreStatus.IDLE,
    )


class RegionalExperimentScoreRule(Protocol):
    """A rule a regional experiment score must pass. Check returns its problems, or none."""

    def check(self, item: RegionalExperimentScore) -> list[str]: ...


@dataclass
class RegionalExperimentScoreAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalExperimentScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class RegionalExperimentScoreCodePrefixRule:
    prefix: str

    def check(self, item: RegionalExperimentScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalExperimentScoreRequiredPartitionRule:
    message: str

    def check(self, item: RegionalExperimentScore) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalExperimentScoreValidator:
    """Runs every rule of a regional experiment score."""

    rules: list[RegionalExperimentScoreRule]

    def validate(self, item: RegionalExperimentScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalExperimentScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalExperimentScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_experiment_score_validator() -> RegionalExperimentScoreValidator:
    return RegionalExperimentScoreValidator(
        rules=[RegionalExperimentScoreAllowedCodeRule(allowed=[]), RegionalExperimentScoreCodePrefixRule(prefix="Q"), RegionalExperimentScoreRequiredPartitionRule(message="regional experiment score needs a value")],
    )


class RegionalExperimentScoreStore(Protocol):
    """Keeps regional experiment scores by code."""

    def find(self, code: str) -> RegionalExperimentScore | None: ...

    def save(self, item: RegionalExperimentScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalExperimentScore]: ...


@dataclass
class MemoryRegionalExperimentScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalExperimentScore]
    order: list[str]

    def find(self, code: str) -> RegionalExperimentScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalExperimentScore) -> None:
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

    def list(self) -> list[RegionalExperimentScore]:
        out: list[RegionalExperimentScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_experiment_score_store() -> RegionalExperimentScoreStore:
    return MemoryRegionalExperimentScoreStore(items={}, order=[])


@dataclass
class CachedRegionalExperimentScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalExperimentScoreStore
    entries: dict[str, RegionalExperimentScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalExperimentScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalExperimentScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalExperimentScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalExperimentScore]:
        return self.inner.list()


def new_cached_regional_experiment_score_store(
    inner: MemoryRegionalExperimentScoreStore,
    ttl: int,
    clock: Clock,
) -> RegionalExperimentScoreStore:
    return CachedRegionalExperimentScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalExperimentScoreQuery:
    """Selects regional experiment scores. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalExperimentScore) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalExperimentScore]) -> list[RegionalExperimentScore]:
        matched: list[RegionalExperimentScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_experiment_scores(
    store: RegionalExperimentScoreStore,
    query: RegionalExperimentScoreQuery,
) -> list[RegionalExperimentScore]:
    return query.apply(store.list())


@dataclass
class RegionalExperimentScoreReport:
    """Totals of regional experiment scores by title."""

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


def build_regional_experiment_score_report(
    title: str,
    items: list[RegionalExperimentScore],
    clock: Clock,
) -> RegionalExperimentScoreReport:
    groups: dict[str, list[RegionalExperimentScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalExperimentScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return RegionalExperimentScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_regional_experiment_score_code(code: str) -> str:
    """Puts a regional experiment score code in its canonical RES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RES-"):
        return clean
    return f"RES-{clean.replace(' ', '-')}"


def merge_regional_experiment_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_regional_experiment_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-experiment-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_experiment_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_fallback_analysis_thresholds_for_score(items: list[FallbackAnalysisThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_regional_experiment_scores_from_threshold(
    items: list[FallbackAnalysisThreshold],
) -> list[RegionalExperimentScore]:
    out: list[RegionalExperimentScore] = []
    for item in items:
        derived = new_regional_experiment_score(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_regional_experiment_score(item: RegionalExperimentScore) -> str:
    return normalize_fallback_analysis_estimate_code(item.code)
