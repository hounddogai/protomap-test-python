"""Dead letter policies: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DeadLetterPolicyStatus(StrEnum):
    """Where a dead letter policy is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DeadLetterPolicy:
    """A dead letter policy. Its code is unique within a tenant."""

    code: str
    label: str
    name: str
    duration_minutes: int
    job_id: str
    category: str
    status: DeadLetterPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterPolicyStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterPolicyStatus) -> bool:
        match self.status:
            case DeadLetterPolicyStatus.NEW:
                return next_ == DeadLetterPolicyStatus.DONE
            case DeadLetterPolicyStatus.QUEUED:
                match next_:
                    case DeadLetterPolicyStatus.DONE | DeadLetterPolicyStatus.FAILED:
                        return True
                return False
            case DeadLetterPolicyStatus.RUNNING:
                return next_ == DeadLetterPolicyStatus.DONE
            case DeadLetterPolicyStatus.DONE:
                return next_ == DeadLetterPolicyStatus.FAILED
        return False

    def move_to(self, next_: DeadLetterPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return float(self.duration_minutes)

    def copy(self) -> DeadLetterPolicy:
        return DeadLetterPolicy(
            code=self.code,
            label=self.label,
            name=self.name,
            duration_minutes=self.duration_minutes,
            job_id=self.job_id,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_dead_letter_policy(code: str, label: str) -> DeadLetterPolicy:
    """Starts a dead letter policy in status new."""
    return DeadLetterPolicy(
        code=code,
        label=label,
        name="",
        duration_minutes=0,
        job_id="",
        category="",
        status=DeadLetterPolicyStatus.NEW,
    )


class DeadLetterPolicyRule(Protocol):
    """A rule a dead letter policy must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterPolicy) -> list[str]: ...


@dataclass
class DeadLetterPolicyJobIdLengthRule:
    max_length: int

    def check(self, item: DeadLetterPolicy) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterPolicyLabelLengthRule:
    max_length: int

    def check(self, item: DeadLetterPolicy) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterPolicyRequiredNameRule:
    message: str

    def check(self, item: DeadLetterPolicy) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterPolicyCodeLengthRule:
    max_length: int

    def check(self, item: DeadLetterPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterPolicyRequiredLabelRule:
    message: str

    def check(self, item: DeadLetterPolicy) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterPolicyValidator:
    """Runs every rule of a dead letter policy."""

    rules: list[DeadLetterPolicyRule]

    def validate(self, item: DeadLetterPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_policy_validator() -> DeadLetterPolicyValidator:
    return DeadLetterPolicyValidator(
        rules=[DeadLetterPolicyJobIdLengthRule(max_length=16), DeadLetterPolicyLabelLengthRule(max_length=86400), DeadLetterPolicyRequiredNameRule(message="dead letter policy needs an entry"), DeadLetterPolicyCodeLengthRule(max_length=86400), DeadLetterPolicyRequiredLabelRule(message="dead letter policy needs an entry")],
    )


class DeadLetterPolicyStore(Protocol):
    """Keeps dead letter policies by code."""

    def find(self, code: str) -> DeadLetterPolicy | None: ...

    def save(self, item: DeadLetterPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterPolicy]: ...


@dataclass
class MemoryDeadLetterPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterPolicy]
    order: list[str]

    def find(self, code: str) -> DeadLetterPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterPolicy) -> None:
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

    def list(self) -> list[DeadLetterPolicy]:
        out: list[DeadLetterPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_policy_store() -> DeadLetterPolicyStore:
    return MemoryDeadLetterPolicyStore(items={}, order=[])


@dataclass
class CachedDeadLetterPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterPolicyStore
    entries: dict[str, DeadLetterPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterPolicy]:
        return self.inner.list()


def new_cached_dead_letter_policy_store(
    inner: MemoryDeadLetterPolicyStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterPolicyStore:
    return CachedDeadLetterPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterPolicyQuery:
    """Selects dead letter policies. Empty fields match all."""

    category: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterPolicy) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterPolicy]) -> list[DeadLetterPolicy]:
        matched: list[DeadLetterPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_policies(store: DeadLetterPolicyStore, query: DeadLetterPolicyQuery) -> list[DeadLetterPolicy]:
    return query.apply(store.list())


class DeadLetterPolicyModifier(Protocol):
    """One step of the dead letter policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterPolicy, value: float) -> float: ...


@dataclass
class RoundingDeadLetterPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeadLetterPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DeadLetterPolicyDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: DeadLetterPolicy, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class MinimumDeadLetterPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeadLetterPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDeadLetterPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeadLetterPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DeadLetterPolicyEngine:
    """Runs the dead letter policy steps in order and keeps a trace of each."""

    steps: list[DeadLetterPolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DeadLetterPolicy) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[DeadLetterPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_dead_letter_policy_engine() -> DeadLetterPolicyEngine:
    return DeadLetterPolicyEngine(
        steps=[RoundingDeadLetterPolicyAdjuster(step=0.25), DeadLetterPolicyDurationMinutesOffsetAdjuster(weight=0.55), MinimumDeadLetterPolicyAdjuster(minimum=36.6), TieredDeadLetterPolicyAdjuster(bounds=[5933.0, 6383.0, 8010.0], rates=[0.94, 1.1, 1.01])],
        trace=[],
        floor=1.3,
        ceiling=15259.9,
    )


@dataclass
class DeadLetterPolicyCoordinator:
    """Moves dead letter policies through their life cycle and keeps a journal of what it did."""

    store: DeadLetterPolicyStore
    validator: DeadLetterPolicyValidator
    clock: Clock
    journal: list[str]
    engine: DeadLetterPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterPolicyStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterPolicyStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter policy {code} not found")
        result = self.engine.price(item)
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


def new_dead_letter_policy_coordinator(store: DeadLetterPolicyStore, clock: Clock) -> DeadLetterPolicyCoordinator:
    return DeadLetterPolicyCoordinator(
        store=store,
        validator=default_dead_letter_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_dead_letter_policy_engine(),
    )


def probe_dead_letter_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dead-letter-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def dead_letter_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
