"""Deployment digests: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.estimate.evaluation_estimate import EvaluationEstimate
from acme_data.domains.mlops.evaluation.estimate.evaluation_policy import classify_evaluation_policy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DeploymentDigestStatus(StrEnum):
    """Where a deployment digest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DeploymentDigest:
    """A deployment digest. Its code is unique within a tenant."""

    code: str
    title: str
    active: bool
    column: str
    window_days: int
    reviewer: str
    status: DeploymentDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentDigestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DeploymentDigestStatus) -> bool:
        match self.status:
            case DeploymentDigestStatus.PROPOSED:
                match next_:
                    case DeploymentDigestStatus.APPROVED:
                        return True
                return False
            case DeploymentDigestStatus.APPROVED:
                return next_ == DeploymentDigestStatus.WITHDRAWN
            case DeploymentDigestStatus.REJECTED:
                match next_:
                    case DeploymentDigestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'deployment digest'} {self.code}"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> DeploymentDigest:
        return DeploymentDigest(
            code=self.code,
            title=self.title,
            active=self.active,
            column=self.column,
            window_days=self.window_days,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_deployment_digest(code: str, title: str) -> DeploymentDigest:
    """Starts a deployment digest in status proposed."""
    return DeploymentDigest(
        code=code,
        title=title,
        active=False,
        column="",
        window_days=0,
        reviewer="",
        status=DeploymentDigestStatus.PROPOSED,
    )


class DeploymentDigestRule(Protocol):
    """A rule a deployment digest must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentDigest) -> list[str]: ...


@dataclass
class DeploymentDigestRequiredTitleRule:
    message: str

    def check(self, item: DeploymentDigest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentDigestRequiredCodeRule:
    message: str

    def check(self, item: DeploymentDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentDigestRequiredReviewerRule:
    message: str

    def check(self, item: DeploymentDigest) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentDigestActiveGuardRule:
    limit: int

    def check(self, item: DeploymentDigest) -> list[str]:
        if item.active and item.window_days > self.limit:
            return [f"window days {item.window_days} exceeds {self.limit} while active"]
        return []


@dataclass
class DeploymentDigestValidator:
    """Runs every rule of a deployment digest."""

    rules: list[DeploymentDigestRule]

    def validate(self, item: DeploymentDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeploymentDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_digest_validator() -> DeploymentDigestValidator:
    return DeploymentDigestValidator(
        rules=[DeploymentDigestRequiredTitleRule(message="deployment digest needs an entry"), DeploymentDigestRequiredCodeRule(message="deployment digest needs an entry"), DeploymentDigestRequiredReviewerRule(message="deployment digest needs this field"), DeploymentDigestActiveGuardRule(limit=64)],
    )


class DeploymentDigestStore(Protocol):
    """Keeps deployment digests by code."""

    def find(self, code: str) -> DeploymentDigest | None: ...

    def save(self, item: DeploymentDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentDigest]: ...


@dataclass
class MemoryDeploymentDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentDigest]
    order: list[str]

    def find(self, code: str) -> DeploymentDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentDigest) -> None:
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

    def list(self) -> list[DeploymentDigest]:
        out: list[DeploymentDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_digest_store() -> DeploymentDigestStore:
    return MemoryDeploymentDigestStore(items={}, order=[])


@dataclass
class CachedDeploymentDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentDigestStore
    entries: dict[str, DeploymentDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentDigest]:
        return self.inner.list()


def new_cached_deployment_digest_store(
    inner: MemoryDeploymentDigestStore,
    ttl: int,
    clock: Clock,
) -> DeploymentDigestStore:
    return CachedDeploymentDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeploymentDigestQuery:
    """Selects deployment digests. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentDigest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentDigest]) -> list[DeploymentDigest]:
        matched: list[DeploymentDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_digests(store: DeploymentDigestStore, query: DeploymentDigestQuery) -> list[DeploymentDigest]:
    return query.apply(store.list())


class DeploymentDigestModifier(Protocol):
    """One step of the deployment digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentDigest, value: float) -> float: ...


@dataclass
class DeploymentDigestWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: DeploymentDigest, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class PercentDeploymentDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedDeploymentDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeploymentDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDeploymentDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeploymentDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDeploymentDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumDeploymentDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeploymentDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DeploymentDigestEngine:
    """Runs the deployment digest steps in order and keeps a trace of each."""

    steps: list[DeploymentDigestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DeploymentDigest) -> float:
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

    def evaluate_all(self, items: list[DeploymentDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_deployment_digest_engine(flags: Registry) -> DeploymentDigestEngine:
    return DeploymentDigestEngine(
        steps=[DeploymentDigestWindowDaysOffsetAdjuster(weight=0.42), PercentDeploymentDigestAdjuster(percent=17.0), FlaggedDeploymentDigestAdjuster(flags=flags, flag="deployment-digest-scheduled", percent=-2.4), TieredDeploymentDigestAdjuster(bounds=[7215.0, 7953.0], rates=[1.06, 1.15]), CapDeploymentDigestAdjuster(cap=21501.0), MinimumDeploymentDigestAdjuster(minimum=38.0)],
        trace=[],
        floor=2.3,
        ceiling=78679.5,
    )


@dataclass
class DeploymentDigestService:
    """Moves deployment digests through their life cycle and keeps a journal of what it did."""

    store: DeploymentDigestStore
    validator: DeploymentDigestValidator
    clock: Clock
    journal: list[str]
    engine: DeploymentDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentDigestStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentDigestStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment digest {code} not found")
        result = self.engine.run(item)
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


def new_deployment_digest_service(
    store: DeploymentDigestStore,
    clock: Clock,
    flags: Registry,
) -> DeploymentDigestService:
    return DeploymentDigestService(
        store=store,
        validator=default_deployment_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_deployment_digest_engine(flags),
    )


def deployment_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def deployment_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87489.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87489.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_deployment_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def deployment_digest_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_evaluation_estimates_for_digest(items: list[EvaluationEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_deployment_digests_from_estimate(items: list[EvaluationEstimate]) -> list[DeploymentDigest]:
    out: list[DeploymentDigest] = []
    for item in items:
        derived = new_deployment_digest(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_deployment_digest(item: DeploymentDigest) -> str:
    return classify_evaluation_policy(item.measured_value())
