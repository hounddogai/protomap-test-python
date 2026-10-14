"""Batched retention rollups: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.consent_rule.consent_batch import ConsentBatch
from acme_data.domains.governance.consent.consent_rule.weighted_consent_rule import classify_weighted_consent_rule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedRetentionRollupStatus(StrEnum):
    """Where a batched retention rollup is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedRetentionRollup:
    """A batched retention rollup. Its code is unique within a tenant."""

    code: str
    title: str
    partition: str
    ends_at: int
    model_id: str
    quantity: int
    drift: float
    status: BatchedRetentionRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedRetentionRollupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedRetentionRollupStatus) -> bool:
        match self.status:
            case BatchedRetentionRollupStatus.CREATED:
                return next_ == BatchedRetentionRollupStatus.VALIDATED or next_ == BatchedRetentionRollupStatus.PUBLISHED
            case BatchedRetentionRollupStatus.VALIDATED:
                match next_:
                    case BatchedRetentionRollupStatus.PUBLISHED | BatchedRetentionRollupStatus.RETIRED:
                        return True
                return False
            case BatchedRetentionRollupStatus.PUBLISHED:
                match next_:
                    case BatchedRetentionRollupStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedRetentionRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched retention rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_exposure(self) -> float:
        return round(float(self.quantity) + float(self.ends_at), 2)

    def copy(self) -> BatchedRetentionRollup:
        return BatchedRetentionRollup(
            code=self.code,
            title=self.title,
            partition=self.partition,
            ends_at=self.ends_at,
            model_id=self.model_id,
            quantity=self.quantity,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_retention_rollup(code: str, title: str) -> BatchedRetentionRollup:
    """Starts a batched retention rollup in status created."""
    return BatchedRetentionRollup(
        code=code,
        title=title,
        partition="",
        ends_at=0,
        model_id="",
        quantity=0,
        drift=0.0,
        status=BatchedRetentionRollupStatus.CREATED,
    )


class BatchedRetentionRollupRule(Protocol):
    """A rule a batched retention rollup must pass. Check returns its problems, or none."""

    def check(self, item: BatchedRetentionRollup) -> list[str]: ...


@dataclass
class BatchedRetentionRollupDriftRangeRule:
    min: float
    max: float

    def check(self, item: BatchedRetentionRollup) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedRetentionRollupModelIdLengthRule:
    max_length: int

    def check(self, item: BatchedRetentionRollup) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedRetentionRollupCodePrefixRule:
    prefix: str

    def check(self, item: BatchedRetentionRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedRetentionRollupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BatchedRetentionRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class BatchedRetentionRollupEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedRetentionRollup) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class BatchedRetentionRollupPartitionLengthRule:
    max_length: int

    def check(self, item: BatchedRetentionRollup) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedRetentionRollupValidator:
    """Runs every rule of a batched retention rollup."""

    rules: list[BatchedRetentionRollupRule]

    def validate(self, item: BatchedRetentionRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedRetentionRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedRetentionRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_retention_rollup_validator() -> BatchedRetentionRollupValidator:
    return BatchedRetentionRollupValidator(
        rules=[BatchedRetentionRollupDriftRangeRule(min=3.6, max=2518.5), BatchedRetentionRollupModelIdLengthRule(max_length=120), BatchedRetentionRollupCodePrefixRule(prefix="REF"), BatchedRetentionRollupAllowedCodeRule(allowed=["global", "adaptive", "global"]), BatchedRetentionRollupEndsAtRangeRule(min=32, max=3600), BatchedRetentionRollupPartitionLengthRule(max_length=32)],
    )


class BatchedRetentionRollupStore(Protocol):
    """Keeps batched retention rollups by code."""

    def find(self, code: str) -> BatchedRetentionRollup | None: ...

    def save(self, item: BatchedRetentionRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedRetentionRollup]: ...


@dataclass
class MemoryBatchedRetentionRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedRetentionRollup]
    order: list[str]

    def find(self, code: str) -> BatchedRetentionRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedRetentionRollup) -> None:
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

    def list(self) -> list[BatchedRetentionRollup]:
        out: list[BatchedRetentionRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_retention_rollup_store() -> BatchedRetentionRollupStore:
    return MemoryBatchedRetentionRollupStore(items={}, order=[])


@dataclass
class CachedBatchedRetentionRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedRetentionRollupStore
    entries: dict[str, BatchedRetentionRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedRetentionRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedRetentionRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedRetentionRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedRetentionRollup]:
        return self.inner.list()


def new_cached_batched_retention_rollup_store(
    inner: MemoryBatchedRetentionRollupStore,
    ttl: int,
    clock: Clock,
) -> BatchedRetentionRollupStore:
    return CachedBatchedRetentionRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedRetentionRollupQuery:
    """Selects batched retention rollups. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedRetentionRollup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedRetentionRollup]) -> list[BatchedRetentionRollup]:
        matched: list[BatchedRetentionRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_retention_rollups(
    store: BatchedRetentionRollupStore,
    query: BatchedRetentionRollupQuery,
) -> list[BatchedRetentionRollup]:
    return query.apply(store.list())


class BatchedRetentionRollupAdjuster(Protocol):
    """One step of the batched retention rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedRetentionRollup, value: float) -> float: ...


@dataclass
class TieredBatchedRetentionRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedRetentionRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingBatchedRetentionRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedRetentionRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleBatchedRetentionRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: BatchedRetentionRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumBatchedRetentionRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedRetentionRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedRetentionRollupDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: BatchedRetentionRollup, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class FlaggedBatchedRetentionRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedRetentionRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedRetentionRollupEngine:
    """Runs the batched retention rollup steps in order and keeps a trace of each."""

    steps: list[BatchedRetentionRollupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedRetentionRollup) -> float:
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

    def evaluate_all(self, items: list[BatchedRetentionRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_retention_rollup_engine(flags: Registry) -> BatchedRetentionRollupEngine:
    return BatchedRetentionRollupEngine(
        steps=[TieredBatchedRetentionRollupAdjuster(bounds=[3200.0, 3987.0, 4223.0, 8076.0], rates=[1.18, 1.05, 1.18, 0.82]), RoundingBatchedRetentionRollupAdjuster(step=1.0), TitleBatchedRetentionRollupAdjuster(factors={"retail": 1.17, "online": 0.84, "east": 0.99}), MinimumBatchedRetentionRollupAdjuster(minimum=24.8), BatchedRetentionRollupDriftOffsetAdjuster(weight=1.4), FlaggedBatchedRetentionRollupAdjuster(flags=flags, flag="batched-retention-rollup-regional", percent=-9.6)],
        trace=[],
        floor=2.9,
        ceiling=49007.9,
    )


@dataclass
class BatchedRetentionRollupReport:
    """Totals of batched retention rollups by title."""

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


def build_batched_retention_rollup_report(
    title: str,
    items: list[BatchedRetentionRollup],
    clock: Clock,
) -> BatchedRetentionRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return BatchedRetentionRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedRetentionRollupService:
    """Moves batched retention rollups through their life cycle and keeps a journal of what it did."""

    store: BatchedRetentionRollupStore
    validator: BatchedRetentionRollupValidator
    clock: Clock
    journal: list[str]
    engine: BatchedRetentionRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched retention rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedRetentionRollupStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched retention rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedRetentionRollupStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched retention rollup {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_retention_rollup_service(
    store: BatchedRetentionRollupStore,
    clock: Clock,
    flags: Registry,
) -> BatchedRetentionRollupService:
    return BatchedRetentionRollupService(
        store=store,
        validator=default_batched_retention_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_retention_rollup_engine(flags),
    )


def probe_batched_retention_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-retention-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_batched_retention_rollup_code(code: str) -> str:
    """Puts a batched retention rollup code in its canonical BRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BRR-"):
        return clean
    return f"BRR-{clean.replace(' ', '-')}"


def batched_retention_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_batched_retention_rollup(score: float) -> str:
    """Names the band a batched retention rollup score falls in."""
    if score < 22.7:
        return "minimal"
    if score < 25.0:
        return "elevated"
    if score < 33.3:
        return "critical"
    if score < 97.6:
        return "watch"
    return "high"


def summarize_consent_batches_for_rollup(items: list[ConsentBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_batched_retention_rollups_from_batch(items: list[ConsentBatch]) -> list[BatchedRetentionRollup]:
    out: list[BatchedRetentionRollup] = []
    for item in items:
        derived = new_batched_retention_rollup(item.code + "-copy", item.label())
        out.append(derived)
    return out


def match_batched_retention_rollup(item: BatchedRetentionRollup) -> str:
    return classify_weighted_consent_rule(item.projected_exposure())
