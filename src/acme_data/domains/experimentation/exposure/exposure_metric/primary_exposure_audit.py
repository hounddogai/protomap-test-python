"""Primary exposure audits: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.analysis_digest.fallback_analysis_digest import (
    classify_fallback_analysis_digest,
)
from acme_data.domains.experimentation.analysis.analysis_digest.primary_analysis_agreement import (
    PrimaryAnalysisAgreement,
)
from acme_data.domains.experimentation.experiment.bundle.batched_experiment_agreement import (
    BatchedExperimentAgreement,
    normalize_batched_experiment_agreement_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryExposureAuditStatus(StrEnum):
    """Where a primary exposure audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryExposureAudit:
    """A primary exposure audit. Its code is unique within a tenant."""

    code: str
    label: str
    null_ratio: float
    threshold: float
    feature_name: str
    status: PrimaryExposureAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryExposureAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryExposureAuditStatus) -> bool:
        match self.status:
            case PrimaryExposureAuditStatus.DRAFT:
                match next_:
                    case PrimaryExposureAuditStatus.PENDING:
                        return True
                return False
            case PrimaryExposureAuditStatus.PENDING:
                return next_ == PrimaryExposureAuditStatus.ACTIVE or next_ == PrimaryExposureAuditStatus.SUSPENDED
            case PrimaryExposureAuditStatus.ACTIVE:
                match next_:
                    case PrimaryExposureAuditStatus.SUSPENDED | PrimaryExposureAuditStatus.CLOSED:
                        return True
                return False
            case PrimaryExposureAuditStatus.SUSPENDED:
                return next_ == PrimaryExposureAuditStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryExposureAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary exposure audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'primary exposure audit'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.threshold * self.null_ratio, 2)

    def copy(self) -> PrimaryExposureAudit:
        return PrimaryExposureAudit(
            code=self.code,
            label=self.label,
            null_ratio=self.null_ratio,
            threshold=self.threshold,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_exposure_audit(code: str, label: str) -> PrimaryExposureAudit:
    """Starts a primary exposure audit in status draft."""
    return PrimaryExposureAudit(
        code=code,
        label=label,
        null_ratio=0.0,
        threshold=0.0,
        feature_name="",
        status=PrimaryExposureAuditStatus.DRAFT,
    )


class PrimaryExposureAuditRule(Protocol):
    """A rule a primary exposure audit must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryExposureAudit) -> list[str]: ...


@dataclass
class PrimaryExposureAuditFeatureNameLengthRule:
    max_length: int

    def check(self, item: PrimaryExposureAudit) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryExposureAuditRequiredFeatureNameRule:
    message: str

    def check(self, item: PrimaryExposureAudit) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryExposureAuditRequiredLabelRule:
    message: str

    def check(self, item: PrimaryExposureAudit) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryExposureAuditRequiredCodeRule:
    message: str

    def check(self, item: PrimaryExposureAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryExposureAuditValidator:
    """Runs every rule of a primary exposure audit."""

    rules: list[PrimaryExposureAuditRule]

    def validate(self, item: PrimaryExposureAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryExposureAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryExposureAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_exposure_audit_validator() -> PrimaryExposureAuditValidator:
    return PrimaryExposureAuditValidator(
        rules=[PrimaryExposureAuditFeatureNameLengthRule(max_length=255), PrimaryExposureAuditRequiredFeatureNameRule(message="primary exposure audit needs an entry"), PrimaryExposureAuditRequiredLabelRule(message="primary exposure audit needs an entry"), PrimaryExposureAuditRequiredCodeRule(message="primary exposure audit needs a value")],
    )


class PrimaryExposureAuditStore(Protocol):
    """Keeps primary exposure audits by code."""

    def find(self, code: str) -> PrimaryExposureAudit | None: ...

    def save(self, item: PrimaryExposureAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryExposureAudit]: ...


@dataclass
class MemoryPrimaryExposureAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryExposureAudit]
    order: list[str]

    def find(self, code: str) -> PrimaryExposureAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryExposureAudit) -> None:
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

    def list(self) -> list[PrimaryExposureAudit]:
        out: list[PrimaryExposureAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_exposure_audit_store() -> PrimaryExposureAuditStore:
    return MemoryPrimaryExposureAuditStore(items={}, order=[])


@dataclass
class CachedPrimaryExposureAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryExposureAuditStore
    entries: dict[str, PrimaryExposureAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryExposureAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryExposureAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryExposureAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryExposureAudit]:
        return self.inner.list()


def new_cached_primary_exposure_audit_store(
    inner: MemoryPrimaryExposureAuditStore,
    ttl: int,
    clock: Clock,
) -> PrimaryExposureAuditStore:
    return CachedPrimaryExposureAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryExposureAuditQuery:
    """Selects primary exposure audits. Empty fields match all."""

    label: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryExposureAudit) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryExposureAudit]) -> list[PrimaryExposureAudit]:
        matched: list[PrimaryExposureAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_exposure_audits(
    store: PrimaryExposureAuditStore,
    query: PrimaryExposureAuditQuery,
) -> list[PrimaryExposureAudit]:
    return query.apply(store.list())


class PrimaryExposureAuditAdjuster(Protocol):
    """One step of the primary exposure audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryExposureAudit, value: float) -> float: ...


@dataclass
class PrimaryExposureAuditNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: PrimaryExposureAudit, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class LabelPrimaryExposureAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PrimaryExposureAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPrimaryExposureAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryExposureAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPrimaryExposureAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryExposureAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryExposureAuditEngine:
    """Runs the primary exposure audit steps in order and keeps a trace of each."""

    steps: list[PrimaryExposureAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryExposureAudit) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryExposureAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_exposure_audit_engine() -> PrimaryExposureAuditEngine:
    return PrimaryExposureAuditEngine(
        steps=[PrimaryExposureAuditNullRatioOffsetAdjuster(weight=0.62), LabelPrimaryExposureAuditAdjuster(factors={"retail": 1.35}), MinimumPrimaryExposureAuditAdjuster(minimum=4.2), TieredPrimaryExposureAuditAdjuster(bounds=[4401.0, 7340.0], rates=[0.94, 0.94])],
        trace=[],
        floor=0.4,
        ceiling=95122.5,
    )


@dataclass
class PrimaryExposureAuditReport:
    """Totals of primary exposure audits by label."""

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


def build_primary_exposure_audit_report(
    title: str,
    items: list[PrimaryExposureAudit],
    clock: Clock,
) -> PrimaryExposureAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryExposureAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryExposureAuditDesk:
    """Moves primary exposure audits through their life cycle and keeps a journal of what it did."""

    store: PrimaryExposureAuditStore
    validator: PrimaryExposureAuditValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryExposureAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary exposure audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryExposureAuditStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary exposure audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryExposureAuditStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary exposure audit {code} not found")
        result = self.engine.run(item)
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


def new_primary_exposure_audit_desk(store: PrimaryExposureAuditStore, clock: Clock) -> PrimaryExposureAuditDesk:
    return PrimaryExposureAuditDesk(
        store=store,
        validator=default_primary_exposure_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_exposure_audit_engine(),
    )


def primary_exposure_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def probe_primary_exposure_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-exposure-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_primary_exposure_audit_code(code: str) -> str:
    """Puts a primary exposure audit code in its canonical PEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PEA-"):
        return clean
    return f"PEA-{clean.replace(' ', '-')}"


def summarize_primary_analysis_agreements_for_audit(items: list[PrimaryAnalysisAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_exposure_audits_from_agreement(
    items: list[PrimaryAnalysisAgreement],
) -> list[PrimaryExposureAudit]:
    out: list[PrimaryExposureAudit] = []
    for item in items:
        derived = new_primary_exposure_audit(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_primary_exposure_audit(item: PrimaryExposureAudit) -> str:
    return classify_fallback_analysis_digest(item.weighted_exposure())


def summarize_batched_experiment_agreements_for_audit(items: list[BatchedExperimentAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_primary_exposure_audits_from_agreement_extra(
    items: list[BatchedExperimentAgreement],
) -> list[PrimaryExposureAudit]:
    out: list[PrimaryExposureAudit] = []
    for item in items:
        derived = new_primary_exposure_audit(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_primary_exposure_audit(item: PrimaryExposureAudit) -> str:
    return normalize_batched_experiment_agreement_code(item.code)
