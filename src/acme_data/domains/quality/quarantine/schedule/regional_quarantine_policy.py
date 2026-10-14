"""Regional quarantine policies: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalQuarantinePolicyStatus(StrEnum):
    """Where a regional quarantine policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalQuarantinePolicy:
    """A regional quarantine policy. Its code is unique within a tenant."""

    code: str
    title: str
    expires_at: int
    starts_at: int
    score: float
    ceiling: float
    job_id: str
    status: RegionalQuarantinePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalQuarantinePolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalQuarantinePolicyStatus) -> bool:
        match self.status:
            case RegionalQuarantinePolicyStatus.PLANNED:
                return next_ == RegionalQuarantinePolicyStatus.IN_PROGRESS or next_ == RegionalQuarantinePolicyStatus.COMPLETED
            case RegionalQuarantinePolicyStatus.SCHEDULED:
                match next_:
                    case RegionalQuarantinePolicyStatus.CANCELLED:
                        return True
                return False
            case RegionalQuarantinePolicyStatus.IN_PROGRESS:
                match next_:
                    case RegionalQuarantinePolicyStatus.COMPLETED:
                        return True
                return False
            case RegionalQuarantinePolicyStatus.COMPLETED:
                return next_ == RegionalQuarantinePolicyStatus.CANCELLED
        return False

    def move_to(self, next_: RegionalQuarantinePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional quarantine policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_exposure(self) -> float:
        return round(self.ceiling - float(self.starts_at), 2)

    def copy(self) -> RegionalQuarantinePolicy:
        return RegionalQuarantinePolicy(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            starts_at=self.starts_at,
            score=self.score,
            ceiling=self.ceiling,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_quarantine_policy(code: str, title: str) -> RegionalQuarantinePolicy:
    """Starts a regional quarantine policy in status planned."""
    return RegionalQuarantinePolicy(
        code=code,
        title=title,
        expires_at=0,
        starts_at=0,
        score=0.0,
        ceiling=0.0,
        job_id="",
        status=RegionalQuarantinePolicyStatus.PLANNED,
    )


class RegionalQuarantinePolicyRule(Protocol):
    """A rule a regional quarantine policy must pass. Check returns its problems, or none."""

    def check(self, item: RegionalQuarantinePolicy) -> list[str]: ...


@dataclass
class RegionalQuarantinePolicyCodePrefixRule:
    prefix: str

    def check(self, item: RegionalQuarantinePolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalQuarantinePolicyTitleLengthRule:
    max_length: int

    def check(self, item: RegionalQuarantinePolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalQuarantinePolicyRequiredJobIdRule:
    message: str

    def check(self, item: RegionalQuarantinePolicy) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalQuarantinePolicyValidator:
    """Runs every rule of a regional quarantine policy."""

    rules: list[RegionalQuarantinePolicyRule]

    def validate(self, item: RegionalQuarantinePolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalQuarantinePolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalQuarantinePolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_quarantine_policy_validator() -> RegionalQuarantinePolicyValidator:
    return RegionalQuarantinePolicyValidator(
        rules=[RegionalQuarantinePolicyCodePrefixRule(prefix="X"), RegionalQuarantinePolicyTitleLengthRule(max_length=3600), RegionalQuarantinePolicyRequiredJobIdRule(message="regional quarantine policy needs this field")],
    )


class RegionalQuarantinePolicyStore(Protocol):
    """Keeps regional quarantine policies by code."""

    def find(self, code: str) -> RegionalQuarantinePolicy | None: ...

    def save(self, item: RegionalQuarantinePolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalQuarantinePolicy]: ...


@dataclass
class MemoryRegionalQuarantinePolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalQuarantinePolicy]
    order: list[str]

    def find(self, code: str) -> RegionalQuarantinePolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalQuarantinePolicy) -> None:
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

    def list(self) -> list[RegionalQuarantinePolicy]:
        out: list[RegionalQuarantinePolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_quarantine_policy_store() -> RegionalQuarantinePolicyStore:
    return MemoryRegionalQuarantinePolicyStore(items={}, order=[])


@dataclass
class CachedRegionalQuarantinePolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalQuarantinePolicyStore
    entries: dict[str, RegionalQuarantinePolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalQuarantinePolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalQuarantinePolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalQuarantinePolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalQuarantinePolicy]:
        return self.inner.list()


def new_cached_regional_quarantine_policy_store(
    inner: MemoryRegionalQuarantinePolicyStore,
    ttl: int,
    clock: Clock,
) -> RegionalQuarantinePolicyStore:
    return CachedRegionalQuarantinePolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalQuarantinePolicyQuery:
    """Selects regional quarantine policies. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalQuarantinePolicy) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalQuarantinePolicy]) -> list[RegionalQuarantinePolicy]:
        matched: list[RegionalQuarantinePolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_quarantine_policies(
    store: RegionalQuarantinePolicyStore,
    query: RegionalQuarantinePolicyQuery,
) -> list[RegionalQuarantinePolicy]:
    return query.apply(store.list())


class RegionalQuarantinePolicyStep(Protocol):
    """One step of the regional quarantine policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalQuarantinePolicy, value: float) -> float: ...


@dataclass
class RoundingRegionalQuarantinePolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalQuarantinePolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRegionalQuarantinePolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalQuarantinePolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalQuarantinePolicyExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: RegionalQuarantinePolicy, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class RegionalQuarantinePolicyEngine:
    """Runs the regional quarantine policy steps in order and keeps a trace of each."""

    steps: list[RegionalQuarantinePolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalQuarantinePolicy) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[RegionalQuarantinePolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_quarantine_policy_engine() -> RegionalQuarantinePolicyEngine:
    return RegionalQuarantinePolicyEngine(
        steps=[RoundingRegionalQuarantinePolicyAdjuster(step=0.5), TieredRegionalQuarantinePolicyAdjuster(bounds=[3893.0, 3948.0, 6995.0], rates=[1.02, 0.89, 1.16]), RegionalQuarantinePolicyExpiresAtOffsetAdjuster(weight=1.73)],
        trace=[],
        floor=1.0,
        ceiling=71647.4,
    )


@dataclass
class RegionalQuarantinePolicyView:
    """How screens and exports show a regional quarantine policy."""

    code: str
    title: str
    expires_at_text: str
    starts_at: str
    score: str
    ceiling: str
    job_id: str
    status_label: str


def to_regional_quarantine_policy_view(item: RegionalQuarantinePolicy) -> RegionalQuarantinePolicyView:
    return RegionalQuarantinePolicyView(
        code=item.code,
        title=item.title,
        expires_at_text=str(item.expires_at),
        starts_at=str(item.starts_at),
        score=format(item.score, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_regional_quarantine_policy_views(
    items: list[RegionalQuarantinePolicy],
) -> list[RegionalQuarantinePolicyView]:
    views: list[RegionalQuarantinePolicyView] = []
    for item in items:
        views.append(to_regional_quarantine_policy_view(item))
    return views


def sum_regional_quarantine_policy_view(view: RegionalQuarantinePolicyView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_starts_at = int(view.starts_at)
    parsed_score = float(view.score)
    return float(parsed_expires_at) + float(parsed_starts_at) + parsed_score


@dataclass
class RegionalQuarantinePolicyCoordinator:
    """Moves regional quarantine policies through their life cycle and keeps a journal of what it did."""

    store: RegionalQuarantinePolicyStore
    validator: RegionalQuarantinePolicyValidator
    clock: Clock
    journal: list[str]
    engine: RegionalQuarantinePolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional quarantine policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalQuarantinePolicyStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional quarantine policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalQuarantinePolicyStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional quarantine policy {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_quarantine_policy_coordinator(
    store: RegionalQuarantinePolicyStore,
    clock: Clock,
) -> RegionalQuarantinePolicyCoordinator:
    return RegionalQuarantinePolicyCoordinator(
        store=store,
        validator=default_regional_quarantine_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_quarantine_policy_engine(),
    )


def regional_quarantine_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98462.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98462.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_regional_quarantine_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-quarantine-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
