"""Batched experiment agreements: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.metric.pending_variant_claim import pending_variant_claim_bucket
from acme_data.domains.experimentation.variant.metric.variant_metric import VariantMetric
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedExperimentAgreementStatus(StrEnum):
    """Where a batched experiment agreement is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedExperimentAgreement:
    """A batched experiment agreement as the experiment team keeps it."""

    code: str
    title: str
    channel: str
    attempts: int
    maximum: float
    accuracy: float
    retries: int
    limit: int
    batch_size: int
    ratio: float
    starts_at: int
    status: BatchedExperimentAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedExperimentAgreementStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedExperimentAgreementStatus) -> bool:
        match self.status:
            case BatchedExperimentAgreementStatus.REQUESTED:
                match next_:
                    case BatchedExperimentAgreementStatus.REVOKED:
                        return True
                return False
            case BatchedExperimentAgreementStatus.GRANTED:
                return next_ == BatchedExperimentAgreementStatus.EXPIRED
            case BatchedExperimentAgreementStatus.REVOKED:
                match next_:
                    case BatchedExperimentAgreementStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedExperimentAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched experiment agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_exposure(self) -> float:
        return round(self.maximum - float(self.attempts), 2)

    def copy(self) -> BatchedExperimentAgreement:
        return BatchedExperimentAgreement(
            code=self.code,
            title=self.title,
            channel=self.channel,
            attempts=self.attempts,
            maximum=self.maximum,
            accuracy=self.accuracy,
            retries=self.retries,
            limit=self.limit,
            batch_size=self.batch_size,
            ratio=self.ratio,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_batched_experiment_agreement(code: str, title: str) -> BatchedExperimentAgreement:
    """Starts a batched experiment agreement in status requested."""
    return BatchedExperimentAgreement(
        code=code,
        title=title,
        channel="",
        attempts=0,
        maximum=0.0,
        accuracy=0.0,
        retries=0,
        limit=0,
        batch_size=0,
        ratio=0.0,
        starts_at=0,
        status=BatchedExperimentAgreementStatus.REQUESTED,
    )


class BatchedExperimentAgreementRule(Protocol):
    """A rule a batched experiment agreement must pass. Check returns its problems, or none."""

    def check(self, item: BatchedExperimentAgreement) -> list[str]: ...


@dataclass
class BatchedExperimentAgreementCodePrefixRule:
    prefix: str

    def check(self, item: BatchedExperimentAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedExperimentAgreementCodeLengthRule:
    max_length: int

    def check(self, item: BatchedExperimentAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedExperimentAgreementMaximumRangeRule:
    min: float
    max: float

    def check(self, item: BatchedExperimentAgreement) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedExperimentAgreementAllowedChannelRule:
    allowed: list[str]

    def check(self, item: BatchedExperimentAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is below minimum"]
        return []


@dataclass
class BatchedExperimentAgreementRetriesRangeRule:
    min: int
    max: int

    def check(self, item: BatchedExperimentAgreement) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedExperimentAgreementAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: BatchedExperimentAgreement) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedExperimentAgreementValidator:
    """Runs every rule of a batched experiment agreement."""

    rules: list[BatchedExperimentAgreementRule]

    def validate(self, item: BatchedExperimentAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedExperimentAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedExperimentAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_experiment_agreement_validator() -> BatchedExperimentAgreementValidator:
    return BatchedExperimentAgreementValidator(
        rules=[BatchedExperimentAgreementCodePrefixRule(prefix="Q"), BatchedExperimentAgreementCodeLengthRule(max_length=1000), BatchedExperimentAgreementMaximumRangeRule(min=3.5, max=4390.9), BatchedExperimentAgreementAllowedChannelRule(allowed=["fallback", "primary"]), BatchedExperimentAgreementRetriesRangeRule(min=16, max=80), BatchedExperimentAgreementAttemptsRangeRule(min=1000, max=3600)],
    )


class BatchedExperimentAgreementStore(Protocol):
    """Keeps batched experiment agreements by code."""

    def find(self, code: str) -> BatchedExperimentAgreement | None: ...

    def save(self, item: BatchedExperimentAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedExperimentAgreement]: ...


@dataclass
class MemoryBatchedExperimentAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedExperimentAgreement]
    order: list[str]

    def find(self, code: str) -> BatchedExperimentAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedExperimentAgreement) -> None:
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

    def list(self) -> list[BatchedExperimentAgreement]:
        out: list[BatchedExperimentAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_experiment_agreement_store() -> BatchedExperimentAgreementStore:
    return MemoryBatchedExperimentAgreementStore(items={}, order=[])


@dataclass
class CachedBatchedExperimentAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedExperimentAgreementStore
    entries: dict[str, BatchedExperimentAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedExperimentAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedExperimentAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedExperimentAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedExperimentAgreement]:
        return self.inner.list()


def new_cached_batched_experiment_agreement_store(
    inner: MemoryBatchedExperimentAgreementStore,
    ttl: int,
    clock: Clock,
) -> BatchedExperimentAgreementStore:
    return CachedBatchedExperimentAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedExperimentAgreementQuery:
    """Selects batched experiment agreements. Empty fields match all."""

    channel: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedExperimentAgreement) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedExperimentAgreement]) -> list[BatchedExperimentAgreement]:
        matched: list[BatchedExperimentAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_experiment_agreements(
    store: BatchedExperimentAgreementStore,
    query: BatchedExperimentAgreementQuery,
) -> list[BatchedExperimentAgreement]:
    return query.apply(store.list())


class BatchedExperimentAgreementModifier(Protocol):
    """One step of the batched experiment agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedExperimentAgreement, value: float) -> float: ...


@dataclass
class MinimumBatchedExperimentAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedExperimentAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChannelBatchedExperimentAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: BatchedExperimentAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedBatchedExperimentAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedExperimentAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedExperimentAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedExperimentAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedExperimentAgreementMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: BatchedExperimentAgreement, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class PercentBatchedExperimentAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedExperimentAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedExperimentAgreementEngine:
    """Runs the batched experiment agreement steps in order and keeps a trace of each."""

    steps: list[BatchedExperimentAgreementModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedExperimentAgreement) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[BatchedExperimentAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_experiment_agreement_engine(flags: Registry) -> BatchedExperimentAgreementEngine:
    return BatchedExperimentAgreementEngine(
        steps=[MinimumBatchedExperimentAgreementAdjuster(minimum=46.8), ChannelBatchedExperimentAgreementAdjuster(factors={"east": 0.8, "west": 1.17, "central": 1.04}), FlaggedBatchedExperimentAgreementAdjuster(flags=flags, flag="batched-experiment-agreement-tiered", percent=7.8), TieredBatchedExperimentAgreementAdjuster(bounds=[7381.0, 9071.0, 9901.0], rates=[1.02, 1.11, 1.18]), BatchedExperimentAgreementMaximumOffsetAdjuster(weight=1.08), PercentBatchedExperimentAgreementAdjuster(percent=-3.1)],
        trace=[],
        floor=4.2,
        ceiling=37206.4,
    )


@dataclass
class BatchedExperimentAgreementView:
    """How screens and exports show a batched experiment agreement."""

    code_text: str
    title: str
    channel_text: str
    attempts: str
    maximum_text: str
    accuracy: str
    retries: str
    limit: str
    batch_size: str
    ratio_text: str
    starts_at: str
    status_label: str


def to_batched_experiment_agreement_view(item: BatchedExperimentAgreement) -> BatchedExperimentAgreementView:
    return BatchedExperimentAgreementView(
        code_text=item.code,
        title=item.title,
        channel_text=item.channel,
        attempts=str(item.attempts),
        maximum_text=format(item.maximum, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        retries=str(item.retries),
        limit=str(item.limit),
        batch_size=str(item.batch_size),
        ratio_text=format(item.ratio, ".2f"),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_batched_experiment_agreement_views(
    items: list[BatchedExperimentAgreement],
) -> list[BatchedExperimentAgreementView]:
    views: list[BatchedExperimentAgreementView] = []
    for item in items:
        views.append(to_batched_experiment_agreement_view(item))
    return views


def sum_batched_experiment_agreement_view(view: BatchedExperimentAgreementView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_maximum = float(view.maximum_text)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_attempts) + parsed_maximum + parsed_accuracy


@dataclass
class BatchedExperimentAgreementReport:
    """Totals of batched experiment agreements by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_batched_experiment_agreement_report(
    title: str,
    items: list[BatchedExperimentAgreement],
    clock: Clock,
) -> BatchedExperimentAgreementReport:
    groups: dict[str, list[BatchedExperimentAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedExperimentAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return BatchedExperimentAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedExperimentAgreementWorkflow:
    """Moves batched experiment agreements through their life cycle and keeps a journal of what it did."""

    store: BatchedExperimentAgreementStore
    validator: BatchedExperimentAgreementValidator
    clock: Clock
    journal: list[str]
    engine: BatchedExperimentAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched experiment agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedExperimentAgreementStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched experiment agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedExperimentAgreementStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched experiment agreement {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_experiment_agreement_workflow(
    store: BatchedExperimentAgreementStore,
    clock: Clock,
    flags: Registry,
) -> BatchedExperimentAgreementWorkflow:
    return BatchedExperimentAgreementWorkflow(
        store=store,
        validator=default_batched_experiment_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_experiment_agreement_engine(flags),
    )


def normalize_batched_experiment_agreement_code(code: str) -> str:
    """Puts a batched experiment agreement code in its canonical BEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BEA-"):
        return clean
    return f"BEA-{clean.replace(' ', '-')}"


def probe_batched_experiment_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-experiment-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_variant_metrics_for_agreement(items: list[VariantMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_batched_experiment_agreements_from_metric(
    items: list[VariantMetric],
) -> list[BatchedExperimentAgreement]:
    out: list[BatchedExperimentAgreement] = []
    for item in items:
        derived = new_batched_experiment_agreement(item.code + "-draft", item.label())
        out.append(derived)
    return out


def resolve_batched_experiment_agreement(item: BatchedExperimentAgreement) -> str:
    return pending_variant_claim_bucket(item.projected_exposure())
