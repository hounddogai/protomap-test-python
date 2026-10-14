"""Batched classification policies: the record, its validation rules, stores, calculation, views, reports, workflow,
and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedClassificationPolicyStatus(StrEnum):
    """Where a batched classification policy is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedClassificationPolicy:
    """One batched classification policy, with what the planners need to act on it."""

    code: str
    label: str
    maximum: float
    model_id: str
    ceiling: float
    status: BatchedClassificationPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedClassificationPolicyStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedClassificationPolicyStatus) -> bool:
        match self.status:
            case BatchedClassificationPolicyStatus.REQUESTED:
                match next_:
                    case BatchedClassificationPolicyStatus.REVOKED:
                        return True
                return False
            case BatchedClassificationPolicyStatus.GRANTED:
                match next_:
                    case BatchedClassificationPolicyStatus.REVOKED | BatchedClassificationPolicyStatus.EXPIRED:
                        return True
                return False
            case BatchedClassificationPolicyStatus.REVOKED:
                return next_ == BatchedClassificationPolicyStatus.EXPIRED
        return False

    def move_to(self, next_: BatchedClassificationPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched classification policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_load(self) -> float:
        return round(self.ceiling + self.maximum, 2)

    def copy(self) -> BatchedClassificationPolicy:
        return BatchedClassificationPolicy(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            model_id=self.model_id,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_classification_policy(code: str, label: str) -> BatchedClassificationPolicy:
    """Starts a batched classification policy in status requested."""
    return BatchedClassificationPolicy(
        code=code,
        label=label,
        maximum=0.0,
        model_id="",
        ceiling=0.0,
        status=BatchedClassificationPolicyStatus.REQUESTED,
    )


class BatchedClassificationPolicyRule(Protocol):
    """A rule a batched classification policy must pass. Check returns its problems, or none."""

    def check(self, item: BatchedClassificationPolicy) -> list[str]: ...


@dataclass
class BatchedClassificationPolicyRequiredCodeRule:
    message: str

    def check(self, item: BatchedClassificationPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedClassificationPolicyMaximumRangeRule:
    min: float
    max: float

    def check(self, item: BatchedClassificationPolicy) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class BatchedClassificationPolicyAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BatchedClassificationPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class BatchedClassificationPolicyValidator:
    """Runs every rule of a batched classification policy."""

    rules: list[BatchedClassificationPolicyRule]

    def validate(self, item: BatchedClassificationPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedClassificationPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedClassificationPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_classification_policy_validator() -> BatchedClassificationPolicyValidator:
    return BatchedClassificationPolicyValidator(
        rules=[BatchedClassificationPolicyRequiredCodeRule(message="batched classification policy needs this field"), BatchedClassificationPolicyMaximumRangeRule(min=8.8, max=4072.1), BatchedClassificationPolicyAllowedCodeRule(allowed=[])],
    )


class BatchedClassificationPolicyStore(Protocol):
    """Keeps batched classification policies by code."""

    def find(self, code: str) -> BatchedClassificationPolicy | None: ...

    def save(self, item: BatchedClassificationPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedClassificationPolicy]: ...


@dataclass
class MemoryBatchedClassificationPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedClassificationPolicy]
    order: list[str]

    def find(self, code: str) -> BatchedClassificationPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedClassificationPolicy) -> None:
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

    def list(self) -> list[BatchedClassificationPolicy]:
        out: list[BatchedClassificationPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_classification_policy_store() -> BatchedClassificationPolicyStore:
    return MemoryBatchedClassificationPolicyStore(items={}, order=[])


@dataclass
class CachedBatchedClassificationPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedClassificationPolicyStore
    entries: dict[str, BatchedClassificationPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedClassificationPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedClassificationPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedClassificationPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedClassificationPolicy]:
        return self.inner.list()


def new_cached_batched_classification_policy_store(
    inner: MemoryBatchedClassificationPolicyStore,
    ttl: int,
    clock: Clock,
) -> BatchedClassificationPolicyStore:
    return CachedBatchedClassificationPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedClassificationPolicyQuery:
    """Selects batched classification policies. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedClassificationPolicy) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedClassificationPolicy]) -> list[BatchedClassificationPolicy]:
        matched: list[BatchedClassificationPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_classification_policies(
    store: BatchedClassificationPolicyStore,
    query: BatchedClassificationPolicyQuery,
) -> list[BatchedClassificationPolicy]:
    return query.apply(store.list())


class BatchedClassificationPolicyFactor(Protocol):
    """One step of the batched classification policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedClassificationPolicy, value: float) -> float: ...


@dataclass
class CapBatchedClassificationPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedClassificationPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelBatchedClassificationPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: BatchedClassificationPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedClassificationPolicyMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: BatchedClassificationPolicy, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class TieredBatchedClassificationPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedClassificationPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentBatchedClassificationPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedClassificationPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBatchedClassificationPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedClassificationPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedClassificationPolicyEngine:
    """Runs the batched classification policy steps in order and keeps a trace of each."""

    steps: list[BatchedClassificationPolicyFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedClassificationPolicy) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedClassificationPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_classification_policy_engine() -> BatchedClassificationPolicyEngine:
    return BatchedClassificationPolicyEngine(
        steps=[CapBatchedClassificationPolicyAdjuster(cap=14632.0), LabelBatchedClassificationPolicyAdjuster(factors={"east": 1.15, "retail": 0.94}), BatchedClassificationPolicyMaximumOffsetAdjuster(weight=0.89), TieredBatchedClassificationPolicyAdjuster(bounds=[6428.0, 7314.0], rates=[0.98, 0.9]), PercentBatchedClassificationPolicyAdjuster(percent=-5.7), MinimumBatchedClassificationPolicyAdjuster(minimum=24.8)],
        trace=[],
        floor=2.7,
        ceiling=97410.5,
    )


@dataclass
class BatchedClassificationPolicyView:
    """How screens and exports show a batched classification policy."""

    code: str
    label: str
    maximum: str
    model_id_text: str
    ceiling: str
    status_label: str


def to_batched_classification_policy_view(item: BatchedClassificationPolicy) -> BatchedClassificationPolicyView:
    return BatchedClassificationPolicyView(
        code=item.code,
        label=item.label,
        maximum=format(item.maximum, ".2f"),
        model_id_text=item.model_id,
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_classification_policy_views(
    items: list[BatchedClassificationPolicy],
) -> list[BatchedClassificationPolicyView]:
    views: list[BatchedClassificationPolicyView] = []
    for item in items:
        views.append(to_batched_classification_policy_view(item))
    return views


def sum_batched_classification_policy_view(view: BatchedClassificationPolicyView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_ceiling = float(view.ceiling)
    return parsed_maximum + parsed_ceiling


@dataclass
class BatchedClassificationPolicyReport:
    """Totals of batched classification policies by label."""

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


def build_batched_classification_policy_report(
    title: str,
    items: list[BatchedClassificationPolicy],
    clock: Clock,
) -> BatchedClassificationPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return BatchedClassificationPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedClassificationPolicyService:
    """Moves batched classification policies through their life cycle and keeps a journal of what it did."""

    store: BatchedClassificationPolicyStore
    validator: BatchedClassificationPolicyValidator
    clock: Clock
    journal: list[str]
    engine: BatchedClassificationPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched classification policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedClassificationPolicyStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched classification policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedClassificationPolicyStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched classification policy {code} not found")
        result = self.engine.evaluate(item)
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


def new_batched_classification_policy_service(
    store: BatchedClassificationPolicyStore,
    clock: Clock,
) -> BatchedClassificationPolicyService:
    return BatchedClassificationPolicyService(
        store=store,
        validator=default_batched_classification_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_classification_policy_engine(),
    )


def batched_classification_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def probe_batched_classification_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-classification-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
