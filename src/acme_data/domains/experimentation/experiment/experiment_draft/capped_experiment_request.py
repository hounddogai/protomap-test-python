"""Capped experiment requests: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class CappedExperimentRequestStatus(StrEnum):
    """Where a capped experiment request is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedExperimentRequest:
    """The record of a capped experiment request and its current status."""

    code: str
    title: str
    locale: str
    created_at: int
    owner_team: str
    status: CappedExperimentRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedExperimentRequestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedExperimentRequestStatus) -> bool:
        match self.status:
            case CappedExperimentRequestStatus.REQUESTED:
                match next_:
                    case CappedExperimentRequestStatus.REVOKED:
                        return True
                return False
            case CappedExperimentRequestStatus.GRANTED:
                match next_:
                    case CappedExperimentRequestStatus.REVOKED:
                        return True
                return False
            case CappedExperimentRequestStatus.REVOKED:
                match next_:
                    case CappedExperimentRequestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedExperimentRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped experiment request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> CappedExperimentRequest:
        return CappedExperimentRequest(
            code=self.code,
            title=self.title,
            locale=self.locale,
            created_at=self.created_at,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_capped_experiment_request(code: str, title: str) -> CappedExperimentRequest:
    """Starts a capped experiment request in status requested."""
    return CappedExperimentRequest(
        code=code,
        title=title,
        locale="",
        created_at=0,
        owner_team="",
        status=CappedExperimentRequestStatus.REQUESTED,
    )


class CappedExperimentRequestRule(Protocol):
    """A rule a capped experiment request must pass. Check returns its problems, or none."""

    def check(self, item: CappedExperimentRequest) -> list[str]: ...


@dataclass
class CappedExperimentRequestOwnerTeamLengthRule:
    max_length: int

    def check(self, item: CappedExperimentRequest) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedExperimentRequestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedExperimentRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class CappedExperimentRequestCodePrefixRule:
    prefix: str

    def check(self, item: CappedExperimentRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedExperimentRequestCodeLengthRule:
    max_length: int

    def check(self, item: CappedExperimentRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedExperimentRequestRequiredOwnerTeamRule:
    message: str

    def check(self, item: CappedExperimentRequest) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedExperimentRequestValidator:
    """Runs every rule of a capped experiment request."""

    rules: list[CappedExperimentRequestRule]

    def validate(self, item: CappedExperimentRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedExperimentRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedExperimentRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_experiment_request_validator() -> CappedExperimentRequestValidator:
    return CappedExperimentRequestValidator(
        rules=[CappedExperimentRequestOwnerTeamLengthRule(max_length=3600), CappedExperimentRequestAllowedCodeRule(allowed=["rolling", "batched"]), CappedExperimentRequestCodePrefixRule(prefix="ACM"), CappedExperimentRequestCodeLengthRule(max_length=16), CappedExperimentRequestRequiredOwnerTeamRule(message="capped experiment request needs this field")],
    )


class CappedExperimentRequestStore(Protocol):
    """Keeps capped experiment requests by code."""

    def find(self, code: str) -> CappedExperimentRequest | None: ...

    def save(self, item: CappedExperimentRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedExperimentRequest]: ...


@dataclass
class MemoryCappedExperimentRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedExperimentRequest]
    order: list[str]

    def find(self, code: str) -> CappedExperimentRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedExperimentRequest) -> None:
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

    def list(self) -> list[CappedExperimentRequest]:
        out: list[CappedExperimentRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_experiment_request_store() -> CappedExperimentRequestStore:
    return MemoryCappedExperimentRequestStore(items={}, order=[])


@dataclass
class CachedCappedExperimentRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedExperimentRequestStore
    entries: dict[str, CappedExperimentRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedExperimentRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedExperimentRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedExperimentRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedExperimentRequest]:
        return self.inner.list()


def new_cached_capped_experiment_request_store(
    inner: MemoryCappedExperimentRequestStore,
    ttl: int,
    clock: Clock,
) -> CappedExperimentRequestStore:
    return CachedCappedExperimentRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedExperimentRequestQuery:
    """Selects capped experiment requests. Empty fields match all."""

    locale: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedExperimentRequest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedExperimentRequest]) -> list[CappedExperimentRequest]:
        matched: list[CappedExperimentRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_experiment_requests(
    store: CappedExperimentRequestStore,
    query: CappedExperimentRequestQuery,
) -> list[CappedExperimentRequest]:
    return query.apply(store.list())


class CappedExperimentRequestModifier(Protocol):
    """One step of the capped experiment request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedExperimentRequest, value: float) -> float: ...


@dataclass
class PercentCappedExperimentRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedExperimentRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedExperimentRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedExperimentRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedExperimentRequestCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: CappedExperimentRequest, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class RoundingCappedExperimentRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedExperimentRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LocaleCappedExperimentRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: CappedExperimentRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedCappedExperimentRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedExperimentRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedExperimentRequestEngine:
    """Runs the capped experiment request steps in order and keeps a trace of each."""

    steps: list[CappedExperimentRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedExperimentRequest) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedExperimentRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_experiment_request_engine(flags: Registry) -> CappedExperimentRequestEngine:
    return CappedExperimentRequestEngine(
        steps=[PercentCappedExperimentRequestAdjuster(percent=3.5), MinimumCappedExperimentRequestAdjuster(minimum=6.5), CappedExperimentRequestCreatedAtOffsetAdjuster(weight=1.46), RoundingCappedExperimentRequestAdjuster(step=1.0), LocaleCappedExperimentRequestAdjuster(factors={"north": 1.19}), FlaggedCappedExperimentRequestAdjuster(flags=flags, flag="capped-experiment-request-primary", percent=9.1)],
        trace=[],
        floor=2.1,
        ceiling=35368.6,
    )


@dataclass
class CappedExperimentRequestWorkflow:
    """Moves capped experiment requests through their life cycle and keeps a journal of what it did."""

    store: CappedExperimentRequestStore
    validator: CappedExperimentRequestValidator
    clock: Clock
    journal: list[str]
    engine: CappedExperimentRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped experiment request {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedExperimentRequestStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped experiment request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedExperimentRequestStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped experiment request {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_experiment_request_workflow(
    store: CappedExperimentRequestStore,
    clock: Clock,
    flags: Registry,
) -> CappedExperimentRequestWorkflow:
    return CappedExperimentRequestWorkflow(
        store=store,
        validator=default_capped_experiment_request_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_experiment_request_engine(flags),
    )


def capped_experiment_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62396.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62396.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_experiment_request_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def capped_experiment_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def capped_experiment_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
