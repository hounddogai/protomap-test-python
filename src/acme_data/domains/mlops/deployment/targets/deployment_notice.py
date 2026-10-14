"""Deployment notices: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class DeploymentNoticeStatus(StrEnum):
    """Where a deployment notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DeploymentNotice:
    """A deployment notice. Its code is unique within a tenant."""

    code: str
    name: str
    partition: str
    country: str
    created_at: int
    status: DeploymentNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DeploymentNoticeStatus) -> bool:
        match self.status:
            case DeploymentNoticeStatus.NEW:
                return next_ == DeploymentNoticeStatus.QUEUED or next_ == DeploymentNoticeStatus.DONE
            case DeploymentNoticeStatus.QUEUED:
                return next_ == DeploymentNoticeStatus.RUNNING or next_ == DeploymentNoticeStatus.DONE
            case DeploymentNoticeStatus.RUNNING:
                return next_ == DeploymentNoticeStatus.FAILED
            case DeploymentNoticeStatus.DONE:
                return next_ == DeploymentNoticeStatus.FAILED
        return False

    def move_to(self, next_: DeploymentNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> DeploymentNotice:
        return DeploymentNotice(
            code=self.code,
            name=self.name,
            partition=self.partition,
            country=self.country,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_deployment_notice(code: str, name: str) -> DeploymentNotice:
    """Starts a deployment notice in status new."""
    return DeploymentNotice(
        code=code,
        name=name,
        partition="",
        country="",
        created_at=0,
        status=DeploymentNoticeStatus.NEW,
    )


class DeploymentNoticeRule(Protocol):
    """A rule a deployment notice must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentNotice) -> list[str]: ...


@dataclass
class DeploymentNoticeCodePrefixRule:
    prefix: str

    def check(self, item: DeploymentNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeploymentNoticeCodeLengthRule:
    max_length: int

    def check(self, item: DeploymentNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentNoticeRequiredPartitionRule:
    message: str

    def check(self, item: DeploymentNotice) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentNoticeValidator:
    """Runs every rule of a deployment notice."""

    rules: list[DeploymentNoticeRule]

    def validate(self, item: DeploymentNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeploymentNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_notice_validator() -> DeploymentNoticeValidator:
    return DeploymentNoticeValidator(
        rules=[DeploymentNoticeCodePrefixRule(prefix="X"), DeploymentNoticeCodeLengthRule(max_length=32), DeploymentNoticeRequiredPartitionRule(message="deployment notice needs an entry")],
    )


class DeploymentNoticeStore(Protocol):
    """Keeps deployment notices by code."""

    def find(self, code: str) -> DeploymentNotice | None: ...

    def save(self, item: DeploymentNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentNotice]: ...


@dataclass
class MemoryDeploymentNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentNotice]
    order: list[str]

    def find(self, code: str) -> DeploymentNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentNotice) -> None:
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

    def list(self) -> list[DeploymentNotice]:
        out: list[DeploymentNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_notice_store() -> DeploymentNoticeStore:
    return MemoryDeploymentNoticeStore(items={}, order=[])


@dataclass
class CachedDeploymentNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentNoticeStore
    entries: dict[str, DeploymentNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentNotice]:
        return self.inner.list()


def new_cached_deployment_notice_store(
    inner: MemoryDeploymentNoticeStore,
    ttl: int,
    clock: Clock,
) -> DeploymentNoticeStore:
    return CachedDeploymentNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeploymentNoticeQuery:
    """Selects deployment notices. Empty fields match all."""

    country: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentNotice) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentNotice]) -> list[DeploymentNotice]:
        matched: list[DeploymentNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_notices(store: DeploymentNoticeStore, query: DeploymentNoticeQuery) -> list[DeploymentNotice]:
    return query.apply(store.list())


class DeploymentNoticeModifier(Protocol):
    """One step of the deployment notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentNotice, value: float) -> float: ...


@dataclass
class CountryDeploymentNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: DeploymentNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumDeploymentNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeploymentNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DeploymentNoticeCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: DeploymentNotice, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class FlaggedDeploymentNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeploymentNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDeploymentNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredDeploymentNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeploymentNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DeploymentNoticeEngine:
    """Runs the deployment notice steps in order and keeps a trace of each."""

    steps: list[DeploymentNoticeModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeploymentNotice) -> float:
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

    def evaluate_all(self, items: list[DeploymentNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_deployment_notice_engine(flags: Registry) -> DeploymentNoticeEngine:
    return DeploymentNoticeEngine(
        steps=[CountryDeploymentNoticeAdjuster(factors={"east": 1.21, "retail": 1.15}), MinimumDeploymentNoticeAdjuster(minimum=37.0), DeploymentNoticeCreatedAtOffsetAdjuster(weight=1.71), FlaggedDeploymentNoticeAdjuster(flags=flags, flag="deployment-notice-seasonal", percent=6.7), CapDeploymentNoticeAdjuster(cap=40982.0), TieredDeploymentNoticeAdjuster(bounds=[2236.0, 4346.0, 5164.0, 5346.0], rates=[0.98, 1.03, 1.05, 0.96])],
        trace=[],
        floor=2.9,
        ceiling=84519.7,
    )


@dataclass
class DeploymentNoticeView:
    """How screens and exports show a deployment notice."""

    code_text: str
    name: str
    partition: str
    country: str
    created_at: str
    status_label: str


def to_deployment_notice_view(item: DeploymentNotice) -> DeploymentNoticeView:
    return DeploymentNoticeView(
        code_text=truncate(item.code, 80),
        name=item.name,
        partition=item.partition,
        country=item.country,
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_deployment_notice_views(items: list[DeploymentNotice]) -> list[DeploymentNoticeView]:
    views: list[DeploymentNoticeView] = []
    for item in items:
        views.append(to_deployment_notice_view(item))
    return views


def sum_deployment_notice_view(view: DeploymentNoticeView) -> float:
    parsed_created_at = int(view.created_at)
    return float(parsed_created_at)


@dataclass
class DeploymentNoticeCoordinator:
    """Moves deployment notices through their life cycle and keeps a journal of what it did."""

    store: DeploymentNoticeStore
    validator: DeploymentNoticeValidator
    clock: Clock
    journal: list[str]
    engine: DeploymentNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentNoticeStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentNoticeStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment notice {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_deployment_notice_coordinator(
    store: DeploymentNoticeStore,
    clock: Clock,
    flags: Registry,
) -> DeploymentNoticeCoordinator:
    return DeploymentNoticeCoordinator(
        store=store,
        validator=default_deployment_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_deployment_notice_engine(flags),
    )


def deployment_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def deployment_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
