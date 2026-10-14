"""Pending training run policies: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingTrainingRunPolicyStatus(StrEnum):
    """Where a pending training run policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingTrainingRunPolicy:
    """A pending training run policy as the training run team keeps it."""

    code: str
    name: str
    external_ref: str
    partition: str
    score: float
    margin: float
    window_days: int
    active: bool
    status: PendingTrainingRunPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingTrainingRunPolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingTrainingRunPolicyStatus) -> bool:
        match self.status:
            case PendingTrainingRunPolicyStatus.PLANNED:
                return next_ == PendingTrainingRunPolicyStatus.SCHEDULED
            case PendingTrainingRunPolicyStatus.SCHEDULED:
                return next_ == PendingTrainingRunPolicyStatus.COMPLETED or next_ == PendingTrainingRunPolicyStatus.CANCELLED
            case PendingTrainingRunPolicyStatus.IN_PROGRESS:
                match next_:
                    case PendingTrainingRunPolicyStatus.COMPLETED:
                        return True
                return False
            case PendingTrainingRunPolicyStatus.COMPLETED:
                match next_:
                    case PendingTrainingRunPolicyStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingTrainingRunPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending training run policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_value(self) -> float:
        return round(float(self.window_days) * self.score, 2)

    def copy(self) -> PendingTrainingRunPolicy:
        return PendingTrainingRunPolicy(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            partition=self.partition,
            score=self.score,
            margin=self.margin,
            window_days=self.window_days,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_training_run_policy(code: str, name: str) -> PendingTrainingRunPolicy:
    """Starts a pending training run policy in status planned."""
    return PendingTrainingRunPolicy(
        code=code,
        name=name,
        external_ref="",
        partition="",
        score=0.0,
        margin=0.0,
        window_days=0,
        active=False,
        status=PendingTrainingRunPolicyStatus.PLANNED,
    )


class PendingTrainingRunPolicyRule(Protocol):
    """A rule a pending training run policy must pass. Check returns its problems, or none."""

    def check(self, item: PendingTrainingRunPolicy) -> list[str]: ...


@dataclass
class PendingTrainingRunPolicyMarginRangeRule:
    min: float
    max: float

    def check(self, item: PendingTrainingRunPolicy) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingTrainingRunPolicyRequiredPartitionRule:
    message: str

    def check(self, item: PendingTrainingRunPolicy) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingTrainingRunPolicyRequiredExternalRefRule:
    message: str

    def check(self, item: PendingTrainingRunPolicy) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingTrainingRunPolicyNameLengthRule:
    max_length: int

    def check(self, item: PendingTrainingRunPolicy) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingTrainingRunPolicyValidator:
    """Runs every rule of a pending training run policy."""

    rules: list[PendingTrainingRunPolicyRule]

    def validate(self, item: PendingTrainingRunPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingTrainingRunPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingTrainingRunPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_training_run_policy_validator() -> PendingTrainingRunPolicyValidator:
    return PendingTrainingRunPolicyValidator(
        rules=[PendingTrainingRunPolicyMarginRangeRule(min=1.3, max=160.1), PendingTrainingRunPolicyRequiredPartitionRule(message="pending training run policy needs an entry"), PendingTrainingRunPolicyRequiredExternalRefRule(message="pending training run policy needs an entry"), PendingTrainingRunPolicyNameLengthRule(max_length=120)],
    )


class PendingTrainingRunPolicyStore(Protocol):
    """Keeps pending training run policies by code."""

    def find(self, code: str) -> PendingTrainingRunPolicy | None: ...

    def save(self, item: PendingTrainingRunPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingTrainingRunPolicy]: ...


@dataclass
class MemoryPendingTrainingRunPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingTrainingRunPolicy]
    order: list[str]

    def find(self, code: str) -> PendingTrainingRunPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingTrainingRunPolicy) -> None:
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

    def list(self) -> list[PendingTrainingRunPolicy]:
        out: list[PendingTrainingRunPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_training_run_policy_store() -> PendingTrainingRunPolicyStore:
    return MemoryPendingTrainingRunPolicyStore(items={}, order=[])


@dataclass
class CachedPendingTrainingRunPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingTrainingRunPolicyStore
    entries: dict[str, PendingTrainingRunPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingTrainingRunPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingTrainingRunPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingTrainingRunPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingTrainingRunPolicy]:
        return self.inner.list()


def new_cached_pending_training_run_policy_store(
    inner: MemoryPendingTrainingRunPolicyStore,
    ttl: int,
    clock: Clock,
) -> PendingTrainingRunPolicyStore:
    return CachedPendingTrainingRunPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingTrainingRunPolicyQuery:
    """Selects pending training run policies. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingTrainingRunPolicy) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingTrainingRunPolicy]) -> list[PendingTrainingRunPolicy]:
        matched: list[PendingTrainingRunPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_training_run_policies(
    store: PendingTrainingRunPolicyStore,
    query: PendingTrainingRunPolicyQuery,
) -> list[PendingTrainingRunPolicy]:
    return query.apply(store.list())


class PendingTrainingRunPolicyModifier(Protocol):
    """One step of the pending training run policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingTrainingRunPolicy, value: float) -> float: ...


@dataclass
class RoundingPendingTrainingRunPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingTrainingRunPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPendingTrainingRunPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingTrainingRunPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPendingTrainingRunPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingTrainingRunPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingTrainingRunPolicyEngine:
    """Runs the pending training run policy steps in order and keeps a trace of each."""

    steps: list[PendingTrainingRunPolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingTrainingRunPolicy) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[PendingTrainingRunPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_training_run_policy_engine(flags: Registry) -> PendingTrainingRunPolicyEngine:
    return PendingTrainingRunPolicyEngine(
        steps=[RoundingPendingTrainingRunPolicyAdjuster(step=0.5), FlaggedPendingTrainingRunPolicyAdjuster(flags=flags, flag="pending-training-run-policy-default", percent=-0.6), MinimumPendingTrainingRunPolicyAdjuster(minimum=40.7)],
        trace=[],
        floor=4.5,
        ceiling=52250.2,
    )


@dataclass
class PendingTrainingRunPolicyView:
    """How screens and exports show a pending training run policy."""

    code_text: str
    name_text: str
    external_ref: str
    partition: str
    score_text: str
    margin: str
    window_days: str
    active: str
    status_label: str


def to_pending_training_run_policy_view(item: PendingTrainingRunPolicy) -> PendingTrainingRunPolicyView:
    return PendingTrainingRunPolicyView(
        code_text=item.code,
        name_text=item.name,
        external_ref=item.external_ref,
        partition=truncate(item.partition, 64),
        score_text=format(item.score, ".2f"),
        margin=format(item.margin, ".2f"),
        window_days=str(item.window_days),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_pending_training_run_policy_views(
    items: list[PendingTrainingRunPolicy],
) -> list[PendingTrainingRunPolicyView]:
    views: list[PendingTrainingRunPolicyView] = []
    for item in items:
        views.append(to_pending_training_run_policy_view(item))
    return views


def sum_pending_training_run_policy_view(view: PendingTrainingRunPolicyView) -> float:
    parsed_score = float(view.score_text)
    parsed_margin = float(view.margin)
    parsed_window_days = int(view.window_days)
    return parsed_score + parsed_margin + float(parsed_window_days)


@dataclass
class PendingTrainingRunPolicyService:
    """Moves pending training run policies through their life cycle and keeps a journal of what it did."""

    store: PendingTrainingRunPolicyStore
    validator: PendingTrainingRunPolicyValidator
    clock: Clock
    journal: list[str]
    engine: PendingTrainingRunPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending training run policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingTrainingRunPolicyStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending training run policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingTrainingRunPolicyStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending training run policy {code} not found")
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


def new_pending_training_run_policy_service(
    store: PendingTrainingRunPolicyStore,
    clock: Clock,
    flags: Registry,
) -> PendingTrainingRunPolicyService:
    return PendingTrainingRunPolicyService(
        store=store,
        validator=default_pending_training_run_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_training_run_policy_engine(flags),
    )


def probe_pending_training_run_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-training-run-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_pending_training_run_policy(score: float) -> str:
    """Names the band a pending training run policy score falls in."""
    if score < 10.1:
        return "critical"
    if score < 89.7:
        return "high"
    return "ok"


def pending_training_run_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
