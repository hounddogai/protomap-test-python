"""Batched audit agreements: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.schedule.primary_consent_schedule import PrimaryConsentSchedule
from acme_data.domains.governance.consent.schedule.strict_consent_preference import (
    normalize_strict_consent_preference_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedAuditAgreementStatus(StrEnum):
    """Where a batched audit agreement is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedAuditAgreement:
    """One batched audit agreement, with what the planners need to act on it."""

    code: str
    label: str
    floor_value: float
    job_id: str
    margin: float
    region: str
    status: BatchedAuditAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedAuditAgreementStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedAuditAgreementStatus) -> bool:
        match self.status:
            case BatchedAuditAgreementStatus.IDLE:
                return next_ == BatchedAuditAgreementStatus.STOPPED
            case BatchedAuditAgreementStatus.WARMING:
                match next_:
                    case BatchedAuditAgreementStatus.READY:
                        return True
                return False
            case BatchedAuditAgreementStatus.READY:
                return next_ == BatchedAuditAgreementStatus.STOPPED
            case BatchedAuditAgreementStatus.DRAINING:
                return next_ == BatchedAuditAgreementStatus.STOPPED
        return False

    def move_to(self, next_: BatchedAuditAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched audit agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_total(self) -> float:
        return round(self.floor_value * self.margin, 2)

    def copy(self) -> BatchedAuditAgreement:
        return BatchedAuditAgreement(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            job_id=self.job_id,
            margin=self.margin,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_batched_audit_agreement(code: str, label: str) -> BatchedAuditAgreement:
    """Starts a batched audit agreement in status idle."""
    return BatchedAuditAgreement(
        code=code,
        label=label,
        floor_value=0.0,
        job_id="",
        margin=0.0,
        region="",
        status=BatchedAuditAgreementStatus.IDLE,
    )


class BatchedAuditAgreementRule(Protocol):
    """A rule a batched audit agreement must pass. Check returns its problems, or none."""

    def check(self, item: BatchedAuditAgreement) -> list[str]: ...


@dataclass
class BatchedAuditAgreementFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: BatchedAuditAgreement) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedAuditAgreementRequiredRegionRule:
    message: str

    def check(self, item: BatchedAuditAgreement) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedAuditAgreementCodeLengthRule:
    max_length: int

    def check(self, item: BatchedAuditAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedAuditAgreementJobIdLengthRule:
    max_length: int

    def check(self, item: BatchedAuditAgreement) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedAuditAgreementMarginRangeRule:
    min: float
    max: float

    def check(self, item: BatchedAuditAgreement) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedAuditAgreementRequiredCodeRule:
    message: str

    def check(self, item: BatchedAuditAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedAuditAgreementValidator:
    """Runs every rule of a batched audit agreement."""

    rules: list[BatchedAuditAgreementRule]

    def validate(self, item: BatchedAuditAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedAuditAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedAuditAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_audit_agreement_validator() -> BatchedAuditAgreementValidator:
    return BatchedAuditAgreementValidator(
        rules=[BatchedAuditAgreementFloorValueRangeRule(min=8.1, max=3771.1), BatchedAuditAgreementRequiredRegionRule(message="batched audit agreement needs a value"), BatchedAuditAgreementCodeLengthRule(max_length=3600), BatchedAuditAgreementJobIdLengthRule(max_length=120), BatchedAuditAgreementMarginRangeRule(min=8.3, max=1149.7), BatchedAuditAgreementRequiredCodeRule(message="batched audit agreement needs this field")],
    )


class BatchedAuditAgreementStore(Protocol):
    """Keeps batched audit agreements by code."""

    def find(self, code: str) -> BatchedAuditAgreement | None: ...

    def save(self, item: BatchedAuditAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedAuditAgreement]: ...


@dataclass
class MemoryBatchedAuditAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedAuditAgreement]
    order: list[str]

    def find(self, code: str) -> BatchedAuditAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedAuditAgreement) -> None:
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

    def list(self) -> list[BatchedAuditAgreement]:
        out: list[BatchedAuditAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_audit_agreement_store() -> BatchedAuditAgreementStore:
    return MemoryBatchedAuditAgreementStore(items={}, order=[])


@dataclass
class CachedBatchedAuditAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedAuditAgreementStore
    entries: dict[str, BatchedAuditAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedAuditAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedAuditAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedAuditAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedAuditAgreement]:
        return self.inner.list()


def new_cached_batched_audit_agreement_store(
    inner: MemoryBatchedAuditAgreementStore,
    ttl: int,
    clock: Clock,
) -> BatchedAuditAgreementStore:
    return CachedBatchedAuditAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedAuditAgreementQuery:
    """Selects batched audit agreements. Empty fields match all."""

    region: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedAuditAgreement) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedAuditAgreement]) -> list[BatchedAuditAgreement]:
        matched: list[BatchedAuditAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_audit_agreements(
    store: BatchedAuditAgreementStore,
    query: BatchedAuditAgreementQuery,
) -> list[BatchedAuditAgreement]:
    return query.apply(store.list())


class BatchedAuditAgreementFactor(Protocol):
    """One step of the batched audit agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedAuditAgreement, value: float) -> float: ...


@dataclass
class RoundingBatchedAuditAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedAuditAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedBatchedAuditAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedAuditAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBatchedAuditAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedAuditAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionBatchedAuditAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: BatchedAuditAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapBatchedAuditAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedAuditAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentBatchedAuditAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedAuditAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedAuditAgreementEngine:
    """Runs the batched audit agreement steps in order and keeps a trace of each."""

    steps: list[BatchedAuditAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedAuditAgreement) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[BatchedAuditAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_audit_agreement_engine(flags: Registry) -> BatchedAuditAgreementEngine:
    return BatchedAuditAgreementEngine(
        steps=[RoundingBatchedAuditAgreementAdjuster(step=1.0), FlaggedBatchedAuditAgreementAdjuster(flags=flags, flag="batched-audit-agreement-legacy", percent=3.4), MinimumBatchedAuditAgreementAdjuster(minimum=6.1), RegionBatchedAuditAgreementAdjuster(factors={"east": 1.24, "north": 1.39, "south": 1.03}), CapBatchedAuditAgreementAdjuster(cap=20721.0), PercentBatchedAuditAgreementAdjuster(percent=16.7)],
        trace=[],
        floor=4.1,
        ceiling=33291.9,
    )


@dataclass
class BatchedAuditAgreementView:
    """How screens and exports show a batched audit agreement."""

    code_text: str
    label: str
    floor_value: str
    job_id: str
    margin: str
    region_text: str
    status_label: str


def to_batched_audit_agreement_view(item: BatchedAuditAgreement) -> BatchedAuditAgreementView:
    return BatchedAuditAgreementView(
        code_text=truncate(item.code, 64),
        label=item.label,
        floor_value=format(item.floor_value, ".2f"),
        job_id=truncate(item.job_id, 120),
        margin=format(item.margin, ".2f"),
        region_text=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_batched_audit_agreement_views(items: list[BatchedAuditAgreement]) -> list[BatchedAuditAgreementView]:
    views: list[BatchedAuditAgreementView] = []
    for item in items:
        views.append(to_batched_audit_agreement_view(item))
    return views


def sum_batched_audit_agreement_view(view: BatchedAuditAgreementView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_margin = float(view.margin)
    return parsed_floor_value + parsed_margin


@dataclass
class BatchedAuditAgreementReport:
    """Totals of batched audit agreements by region."""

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


def build_batched_audit_agreement_report(
    title: str,
    items: list[BatchedAuditAgreement],
    clock: Clock,
) -> BatchedAuditAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return BatchedAuditAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedAuditAgreementWorkflow:
    """Moves batched audit agreements through their life cycle and keeps a journal of what it did."""

    store: BatchedAuditAgreementStore
    validator: BatchedAuditAgreementValidator
    clock: Clock
    journal: list[str]
    engine: BatchedAuditAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched audit agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedAuditAgreementStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched audit agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedAuditAgreementStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched audit agreement {code} not found")
        result = self.engine.evaluate(item)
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


def new_batched_audit_agreement_workflow(
    store: BatchedAuditAgreementStore,
    clock: Clock,
    flags: Registry,
) -> BatchedAuditAgreementWorkflow:
    return BatchedAuditAgreementWorkflow(
        store=store,
        validator=default_batched_audit_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_audit_agreement_engine(flags),
    )


def classify_batched_audit_agreement(score: float) -> str:
    """Names the band a batched audit agreement score falls in."""
    if score < 28.4:
        return "critical"
    if score < 51.1:
        return "ok"
    if score < 66.0:
        return "low"
    if score < 84.8:
        return "high"
    return "minimal"


def merge_batched_audit_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_batched_audit_agreement_code(code: str) -> str:
    """Puts a batched audit agreement code in its canonical BAA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BAA-"):
        return clean
    return f"BAA-{clean.replace(' ', '-')}"


def probe_batched_audit_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-audit-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_primary_consent_schedules_for_agreement(items: list[PrimaryConsentSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_batched_audit_agreements_from_schedule(
    items: list[PrimaryConsentSchedule],
) -> list[BatchedAuditAgreement]:
    out: list[BatchedAuditAgreement] = []
    for item in items:
        derived = new_batched_audit_agreement(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def plan_batched_audit_agreement(item: BatchedAuditAgreement) -> str:
    return normalize_strict_consent_preference_code(item.code)
