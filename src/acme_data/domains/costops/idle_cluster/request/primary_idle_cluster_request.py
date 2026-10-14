"""Primary idle cluster requests: the record, its validation rules, stores, calculation, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.proposal.adaptive_budget_proposal import classify_adaptive_budget_proposal
from acme_data.domains.costops.budget.proposal.default_budget_cycle import DefaultBudgetCycle
from acme_data.domains.costops.chargeback.chargeback_checkpoint.lenient_chargeback_checkpoint import (
    LenientChargebackCheckpoint,
    normalize_lenient_chargeback_checkpoint_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryIdleClusterRequestStatus(StrEnum):
    """Where a primary idle cluster request is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryIdleClusterRequest:
    """A primary idle cluster request as the idle cluster team keeps it."""

    code: str
    label: str
    column: str
    sequence: int
    limit: int
    external_ref: str
    weight: float
    contact_email: str
    currency: str
    threshold: float
    status: PrimaryIdleClusterRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryIdleClusterRequestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryIdleClusterRequestStatus) -> bool:
        match self.status:
            case PrimaryIdleClusterRequestStatus.NEW:
                match next_:
                    case PrimaryIdleClusterRequestStatus.DONE | PrimaryIdleClusterRequestStatus.FAILED:
                        return True
                return False
            case PrimaryIdleClusterRequestStatus.QUEUED:
                match next_:
                    case PrimaryIdleClusterRequestStatus.DONE:
                        return True
                return False
            case PrimaryIdleClusterRequestStatus.RUNNING:
                match next_:
                    case PrimaryIdleClusterRequestStatus.DONE:
                        return True
                return False
            case PrimaryIdleClusterRequestStatus.DONE:
                match next_:
                    case PrimaryIdleClusterRequestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryIdleClusterRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary idle cluster request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_load(self) -> float:
        return round(self.threshold - float(self.sequence), 2)

    def copy(self) -> PrimaryIdleClusterRequest:
        return PrimaryIdleClusterRequest(
            code=self.code,
            label=self.label,
            column=self.column,
            sequence=self.sequence,
            limit=self.limit,
            external_ref=self.external_ref,
            weight=self.weight,
            contact_email=self.contact_email,
            currency=self.currency,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_idle_cluster_request(code: str, label: str) -> PrimaryIdleClusterRequest:
    """Starts a primary idle cluster request in status new."""
    return PrimaryIdleClusterRequest(
        code=code,
        label=label,
        column="",
        sequence=0,
        limit=0,
        external_ref="",
        weight=0.0,
        contact_email="",
        currency="",
        threshold=0.0,
        status=PrimaryIdleClusterRequestStatus.NEW,
    )


class PrimaryIdleClusterRequestRule(Protocol):
    """A rule a primary idle cluster request must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryIdleClusterRequest) -> list[str]: ...


@dataclass
class PrimaryIdleClusterRequestLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryIdleClusterRequest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryIdleClusterRequestLimitRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryIdleClusterRequest) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryIdleClusterRequestThresholdRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryIdleClusterRequest) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryIdleClusterRequestCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryIdleClusterRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryIdleClusterRequestCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryIdleClusterRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryIdleClusterRequestValidator:
    """Runs every rule of a primary idle cluster request."""

    rules: list[PrimaryIdleClusterRequestRule]

    def validate(self, item: PrimaryIdleClusterRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryIdleClusterRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryIdleClusterRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_idle_cluster_request_validator() -> PrimaryIdleClusterRequestValidator:
    return PrimaryIdleClusterRequestValidator(
        rules=[PrimaryIdleClusterRequestLabelLengthRule(max_length=3600), PrimaryIdleClusterRequestLimitRangeRule(min=64, max=3600), PrimaryIdleClusterRequestThresholdRangeRule(min=0.6, max=1694.8), PrimaryIdleClusterRequestCodePrefixRule(prefix="X"), PrimaryIdleClusterRequestCodeLengthRule(max_length=64)],
    )


class PrimaryIdleClusterRequestStore(Protocol):
    """Keeps primary idle cluster requests by code."""

    def find(self, code: str) -> PrimaryIdleClusterRequest | None: ...

    def save(self, item: PrimaryIdleClusterRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryIdleClusterRequest]: ...


@dataclass
class MemoryPrimaryIdleClusterRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryIdleClusterRequest]
    order: list[str]

    def find(self, code: str) -> PrimaryIdleClusterRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryIdleClusterRequest) -> None:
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

    def list(self) -> list[PrimaryIdleClusterRequest]:
        out: list[PrimaryIdleClusterRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_idle_cluster_request_store() -> PrimaryIdleClusterRequestStore:
    return MemoryPrimaryIdleClusterRequestStore(items={}, order=[])


@dataclass
class CachedPrimaryIdleClusterRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryIdleClusterRequestStore
    entries: dict[str, PrimaryIdleClusterRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryIdleClusterRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryIdleClusterRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryIdleClusterRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryIdleClusterRequest]:
        return self.inner.list()


def new_cached_primary_idle_cluster_request_store(
    inner: MemoryPrimaryIdleClusterRequestStore,
    ttl: int,
    clock: Clock,
) -> PrimaryIdleClusterRequestStore:
    return CachedPrimaryIdleClusterRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryIdleClusterRequestQuery:
    """Selects primary idle cluster requests. Empty fields match all."""

    label: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryIdleClusterRequest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryIdleClusterRequest]) -> list[PrimaryIdleClusterRequest]:
        matched: list[PrimaryIdleClusterRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_idle_cluster_requests(
    store: PrimaryIdleClusterRequestStore,
    query: PrimaryIdleClusterRequestQuery,
) -> list[PrimaryIdleClusterRequest]:
    return query.apply(store.list())


class PrimaryIdleClusterRequestStep(Protocol):
    """One step of the primary idle cluster request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryIdleClusterRequest, value: float) -> float: ...


@dataclass
class PrimaryIdleClusterRequestThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: PrimaryIdleClusterRequest, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class CapPrimaryIdleClusterRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryIdleClusterRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPrimaryIdleClusterRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryIdleClusterRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingPrimaryIdleClusterRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryIdleClusterRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPrimaryIdleClusterRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryIdleClusterRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryIdleClusterRequestEngine:
    """Runs the primary idle cluster request steps in order and keeps a trace of each."""

    steps: list[PrimaryIdleClusterRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryIdleClusterRequest) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[PrimaryIdleClusterRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_idle_cluster_request_engine(flags: Registry) -> PrimaryIdleClusterRequestEngine:
    return PrimaryIdleClusterRequestEngine(
        steps=[PrimaryIdleClusterRequestThresholdOffsetAdjuster(weight=0.93), CapPrimaryIdleClusterRequestAdjuster(cap=5414.0), MinimumPrimaryIdleClusterRequestAdjuster(minimum=33.1), RoundingPrimaryIdleClusterRequestAdjuster(step=0.5), FlaggedPrimaryIdleClusterRequestAdjuster(flags=flags, flag="primary-idle-cluster-request-tiered", percent=-0.2)],
        trace=[],
        floor=1.9,
        ceiling=85161.7,
    )


@dataclass
class PrimaryIdleClusterRequestReport:
    """Totals of primary idle cluster requests by label."""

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


def build_primary_idle_cluster_request_report(
    title: str,
    items: list[PrimaryIdleClusterRequest],
    clock: Clock,
) -> PrimaryIdleClusterRequestReport:
    groups: dict[str, list[PrimaryIdleClusterRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryIdleClusterRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return PrimaryIdleClusterRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryIdleClusterRequestWorkflow:
    """Moves primary idle cluster requests through their life cycle and keeps a journal of what it did."""

    store: PrimaryIdleClusterRequestStore
    validator: PrimaryIdleClusterRequestValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryIdleClusterRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary idle cluster request {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryIdleClusterRequestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary idle cluster request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryIdleClusterRequestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary idle cluster request {code} not found")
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


def new_primary_idle_cluster_request_workflow(
    store: PrimaryIdleClusterRequestStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryIdleClusterRequestWorkflow:
    return PrimaryIdleClusterRequestWorkflow(
        store=store,
        validator=default_primary_idle_cluster_request_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_idle_cluster_request_engine(flags),
    )


def primary_idle_cluster_request_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_primary_idle_cluster_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_primary_idle_cluster_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-idle-cluster-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_primary_idle_cluster_request(score: float) -> str:
    """Names the band a primary idle cluster request score falls in."""
    if score < 7.6:
        return "high"
    if score < 77.0:
        return "elevated"
    if score < 82.9:
        return "watch"
    if score < 96.6:
        return "minimal"
    return "ok"


def summarize_lenient_chargeback_checkpoints_for_request(
    items: list[LenientChargebackCheckpoint],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_primary_idle_cluster_requests_from_checkpoint(
    items: list[LenientChargebackCheckpoint],
) -> list[PrimaryIdleClusterRequest]:
    out: list[PrimaryIdleClusterRequest] = []
    for item in items:
        derived = new_primary_idle_cluster_request(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_primary_idle_cluster_request(item: PrimaryIdleClusterRequest) -> str:
    return normalize_lenient_chargeback_checkpoint_code(item.code)


def summarize_default_budget_cycles_for_request(items: list[DefaultBudgetCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_primary_idle_cluster_requests_from_cycle(
    items: list[DefaultBudgetCycle],
) -> list[PrimaryIdleClusterRequest]:
    out: list[PrimaryIdleClusterRequest] = []
    for item in items:
        derived = new_primary_idle_cluster_request(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_primary_idle_cluster_request(item: PrimaryIdleClusterRequest) -> str:
    return classify_adaptive_budget_proposal(item.adjusted_load())
