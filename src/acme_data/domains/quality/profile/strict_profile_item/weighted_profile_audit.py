"""Weighted profile audits: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.preference.capped_expectation_segment import (
    CappedExpectationSegment,
    normalize_capped_expectation_segment_code,
)
from acme_data.domains.quality.quarantine.rule.batched_quarantine_rule import batched_quarantine_rule_weight
from acme_data.domains.quality.quarantine.rule.capped_quarantine_adjustment import CappedQuarantineAdjustment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedProfileAuditStatus(StrEnum):
    """Where a weighted profile audit is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedProfileAudit:
    """One weighted profile audit, with what the planners need to act on it."""

    code: str
    label: str
    archived: bool
    partition: str
    window_days: int
    accuracy: float
    watermark: int
    source: str
    status: WeightedProfileAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedProfileAuditStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedProfileAuditStatus) -> bool:
        match self.status:
            case WeightedProfileAuditStatus.REQUESTED:
                match next_:
                    case WeightedProfileAuditStatus.EXPIRED:
                        return True
                return False
            case WeightedProfileAuditStatus.GRANTED:
                match next_:
                    case WeightedProfileAuditStatus.EXPIRED:
                        return True
                return False
            case WeightedProfileAuditStatus.REVOKED:
                return next_ == WeightedProfileAuditStatus.EXPIRED
        return False

    def move_to(self, next_: WeightedProfileAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted profile audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_exposure(self) -> float:
        return round(float(self.window_days) - self.accuracy, 2)

    def copy(self) -> WeightedProfileAudit:
        return WeightedProfileAudit(
            code=self.code,
            label=self.label,
            archived=self.archived,
            partition=self.partition,
            window_days=self.window_days,
            accuracy=self.accuracy,
            watermark=self.watermark,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_weighted_profile_audit(code: str, label: str) -> WeightedProfileAudit:
    """Starts a weighted profile audit in status requested."""
    return WeightedProfileAudit(
        code=code,
        label=label,
        archived=False,
        partition="",
        window_days=0,
        accuracy=0.0,
        watermark=0,
        source="",
        status=WeightedProfileAuditStatus.REQUESTED,
    )


class WeightedProfileAuditRule(Protocol):
    """A rule a weighted profile audit must pass. Check returns its problems, or none."""

    def check(self, item: WeightedProfileAudit) -> list[str]: ...


@dataclass
class WeightedProfileAuditCodePrefixRule:
    prefix: str

    def check(self, item: WeightedProfileAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedProfileAuditRequiredPartitionRule:
    message: str

    def check(self, item: WeightedProfileAudit) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedProfileAuditRequiredCodeRule:
    message: str

    def check(self, item: WeightedProfileAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedProfileAuditValidator:
    """Runs every rule of a weighted profile audit."""

    rules: list[WeightedProfileAuditRule]

    def validate(self, item: WeightedProfileAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedProfileAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedProfileAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_profile_audit_validator() -> WeightedProfileAuditValidator:
    return WeightedProfileAuditValidator(
        rules=[WeightedProfileAuditCodePrefixRule(prefix="Q"), WeightedProfileAuditRequiredPartitionRule(message="weighted profile audit needs an entry"), WeightedProfileAuditRequiredCodeRule(message="weighted profile audit needs this field")],
    )


class WeightedProfileAuditStore(Protocol):
    """Keeps weighted profile audits by code."""

    def find(self, code: str) -> WeightedProfileAudit | None: ...

    def save(self, item: WeightedProfileAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedProfileAudit]: ...


@dataclass
class MemoryWeightedProfileAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedProfileAudit]
    order: list[str]

    def find(self, code: str) -> WeightedProfileAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedProfileAudit) -> None:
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

    def list(self) -> list[WeightedProfileAudit]:
        out: list[WeightedProfileAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_profile_audit_store() -> WeightedProfileAuditStore:
    return MemoryWeightedProfileAuditStore(items={}, order=[])


@dataclass
class CachedWeightedProfileAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedProfileAuditStore
    entries: dict[str, WeightedProfileAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedProfileAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedProfileAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedProfileAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedProfileAudit]:
        return self.inner.list()


def new_cached_weighted_profile_audit_store(
    inner: MemoryWeightedProfileAuditStore,
    ttl: int,
    clock: Clock,
) -> WeightedProfileAuditStore:
    return CachedWeightedProfileAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedProfileAuditQuery:
    """Selects weighted profile audits. Empty fields match all."""

    source: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedProfileAudit) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedProfileAudit]) -> list[WeightedProfileAudit]:
        matched: list[WeightedProfileAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_profile_audits(
    store: WeightedProfileAuditStore,
    query: WeightedProfileAuditQuery,
) -> list[WeightedProfileAudit]:
    return query.apply(store.list())


class WeightedProfileAuditModifier(Protocol):
    """One step of the weighted profile audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedProfileAudit, value: float) -> float: ...


@dataclass
class FlaggedWeightedProfileAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedProfileAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapWeightedProfileAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedProfileAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingWeightedProfileAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedProfileAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedProfileAuditEngine:
    """Runs the weighted profile audit steps in order and keeps a trace of each."""

    steps: list[WeightedProfileAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedProfileAudit) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedProfileAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_profile_audit_engine(flags: Registry) -> WeightedProfileAuditEngine:
    return WeightedProfileAuditEngine(
        steps=[FlaggedWeightedProfileAuditAdjuster(flags=flags, flag="weighted-profile-audit-default", percent=4.2), CapWeightedProfileAuditAdjuster(cap=46021.0), RoundingWeightedProfileAuditAdjuster(step=0.05)],
        trace=[],
        floor=2.4,
        ceiling=8717.0,
    )


@dataclass
class WeightedProfileAuditReport:
    """Totals of weighted profile audits by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_weighted_profile_audit_report(
    title: str,
    items: list[WeightedProfileAudit],
    clock: Clock,
) -> WeightedProfileAuditReport:
    groups: dict[str, list[WeightedProfileAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedProfileAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return WeightedProfileAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedProfileAuditCoordinator:
    """Moves weighted profile audits through their life cycle and keeps a journal of what it did."""

    store: WeightedProfileAuditStore
    validator: WeightedProfileAuditValidator
    clock: Clock
    journal: list[str]
    engine: WeightedProfileAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted profile audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedProfileAuditStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted profile audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedProfileAuditStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted profile audit {code} not found")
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


def new_weighted_profile_audit_coordinator(
    store: WeightedProfileAuditStore,
    clock: Clock,
    flags: Registry,
) -> WeightedProfileAuditCoordinator:
    return WeightedProfileAuditCoordinator(
        store=store,
        validator=default_weighted_profile_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_profile_audit_engine(flags),
    )


def merge_weighted_profile_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_profile_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def classify_weighted_profile_audit(score: float) -> str:
    """Names the band a weighted profile audit score falls in."""
    if score < 4.9:
        return "elevated"
    if score < 7.1:
        return "minimal"
    if score < 85.5:
        return "ok"
    if score < 89.3:
        return "critical"
    return "high"


def probe_weighted_profile_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-profile-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_capped_quarantine_adjustments_for_audit(items: list[CappedQuarantineAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_weighted_profile_audits_from_adjustment(
    items: list[CappedQuarantineAdjustment],
) -> list[WeightedProfileAudit]:
    out: list[WeightedProfileAudit] = []
    for item in items:
        derived = new_weighted_profile_audit(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_weighted_profile_audit(item: WeightedProfileAudit) -> float:
    return batched_quarantine_rule_weight(3, True)


def summarize_capped_expectation_segments_for_audit(items: list[CappedExpectationSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_weighted_profile_audits_from_segment(
    items: list[CappedExpectationSegment],
) -> list[WeightedProfileAudit]:
    out: list[WeightedProfileAudit] = []
    for item in items:
        derived = new_weighted_profile_audit(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_weighted_profile_audit(item: WeightedProfileAudit) -> str:
    return normalize_capped_expectation_segment_code(item.code)
