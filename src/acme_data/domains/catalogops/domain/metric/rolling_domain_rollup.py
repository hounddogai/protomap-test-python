"""Rolling domain rollups: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingDomainRollupStatus(StrEnum):
    """Where a rolling domain rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingDomainRollup:
    """The record of a rolling domain rollup and its current status."""

    code: str
    label: str
    duration_minutes: int
    external_ref: str
    score: float
    revision: int
    capacity: int
    source: str
    visible: bool
    approved: bool
    limit: int
    status: RollingDomainRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingDomainRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingDomainRollupStatus) -> bool:
        match self.status:
            case RollingDomainRollupStatus.DRAFT:
                return next_ == RollingDomainRollupStatus.PENDING or next_ == RollingDomainRollupStatus.CLOSED
            case RollingDomainRollupStatus.PENDING:
                return next_ == RollingDomainRollupStatus.SUSPENDED or next_ == RollingDomainRollupStatus.CLOSED
            case RollingDomainRollupStatus.ACTIVE:
                match next_:
                    case RollingDomainRollupStatus.CLOSED:
                        return True
                return False
            case RollingDomainRollupStatus.SUSPENDED:
                return next_ == RollingDomainRollupStatus.CLOSED
        return False

    def move_to(self, next_: RollingDomainRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling domain rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_volume(self) -> float:
        return round(self.score + float(self.limit), 2)

    def copy(self) -> RollingDomainRollup:
        return RollingDomainRollup(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            external_ref=self.external_ref,
            score=self.score,
            revision=self.revision,
            capacity=self.capacity,
            source=self.source,
            visible=self.visible,
            approved=self.approved,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_rolling_domain_rollup(code: str, label: str) -> RollingDomainRollup:
    """Starts a rolling domain rollup in status draft."""
    return RollingDomainRollup(
        code=code,
        label=label,
        duration_minutes=0,
        external_ref="",
        score=0.0,
        revision=0,
        capacity=0,
        source="",
        visible=False,
        approved=False,
        limit=0,
        status=RollingDomainRollupStatus.DRAFT,
    )


class RollingDomainRollupRule(Protocol):
    """A rule a rolling domain rollup must pass. Check returns its problems, or none."""

    def check(self, item: RollingDomainRollup) -> list[str]: ...


@dataclass
class RollingDomainRollupVisibleGuardRule:
    limit: int

    def check(self, item: RollingDomainRollup) -> list[str]:
        if item.visible and item.duration_minutes > self.limit:
            return [f"duration minutes {item.duration_minutes} exceeds {self.limit} while visible"]
        return []


@dataclass
class RollingDomainRollupRequiredLabelRule:
    message: str

    def check(self, item: RollingDomainRollup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingDomainRollupRequiredCodeRule:
    message: str

    def check(self, item: RollingDomainRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingDomainRollupDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: RollingDomainRollup) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class RollingDomainRollupCapacityRangeRule:
    min: int
    max: int

    def check(self, item: RollingDomainRollup) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingDomainRollupValidator:
    """Runs every rule of a rolling domain rollup."""

    rules: list[RollingDomainRollupRule]

    def validate(self, item: RollingDomainRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingDomainRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingDomainRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_domain_rollup_validator() -> RollingDomainRollupValidator:
    return RollingDomainRollupValidator(
        rules=[RollingDomainRollupVisibleGuardRule(limit=32), RollingDomainRollupRequiredLabelRule(message="rolling domain rollup needs an entry"), RollingDomainRollupRequiredCodeRule(message="rolling domain rollup needs this field"), RollingDomainRollupDurationMinutesRangeRule(min=64, max=255), RollingDomainRollupCapacityRangeRule(min=16, max=1000)],
    )


class RollingDomainRollupStore(Protocol):
    """Keeps rolling domain rollups by code."""

    def find(self, code: str) -> RollingDomainRollup | None: ...

    def save(self, item: RollingDomainRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingDomainRollup]: ...


@dataclass
class MemoryRollingDomainRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingDomainRollup]
    order: list[str]

    def find(self, code: str) -> RollingDomainRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingDomainRollup) -> None:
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

    def list(self) -> list[RollingDomainRollup]:
        out: list[RollingDomainRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_domain_rollup_store() -> RollingDomainRollupStore:
    return MemoryRollingDomainRollupStore(items={}, order=[])


@dataclass
class CachedRollingDomainRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingDomainRollupStore
    entries: dict[str, RollingDomainRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingDomainRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingDomainRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingDomainRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingDomainRollup]:
        return self.inner.list()


def new_cached_rolling_domain_rollup_store(
    inner: MemoryRollingDomainRollupStore,
    ttl: int,
    clock: Clock,
) -> RollingDomainRollupStore:
    return CachedRollingDomainRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingDomainRollupQuery:
    """Selects rolling domain rollups. Empty fields match all."""

    source: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingDomainRollup) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingDomainRollup]) -> list[RollingDomainRollup]:
        matched: list[RollingDomainRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_domain_rollups(
    store: RollingDomainRollupStore,
    query: RollingDomainRollupQuery,
) -> list[RollingDomainRollup]:
    return query.apply(store.list())


class RollingDomainRollupStep(Protocol):
    """One step of the rolling domain rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingDomainRollup, value: float) -> float: ...


@dataclass
class FlaggedRollingDomainRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingDomainRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollingDomainRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingDomainRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRollingDomainRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingDomainRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRollingDomainRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingDomainRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingDomainRollupEngine:
    """Runs the rolling domain rollup steps in order and keeps a trace of each."""

    steps: list[RollingDomainRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingDomainRollup) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[RollingDomainRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_domain_rollup_engine(flags: Registry) -> RollingDomainRollupEngine:
    return RollingDomainRollupEngine(
        steps=[FlaggedRollingDomainRollupAdjuster(flags=flags, flag="rolling-domain-rollup-global", percent=4.5), CapRollingDomainRollupAdjuster(cap=29397.0), MinimumRollingDomainRollupAdjuster(minimum=37.9), PercentRollingDomainRollupAdjuster(percent=-11.2)],
        trace=[],
        floor=4.0,
        ceiling=33325.7,
    )


@dataclass
class RollingDomainRollupCoordinator:
    """Moves rolling domain rollups through their life cycle and keeps a journal of what it did."""

    store: RollingDomainRollupStore
    validator: RollingDomainRollupValidator
    clock: Clock
    journal: list[str]
    engine: RollingDomainRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling domain rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingDomainRollupStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling domain rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingDomainRollupStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling domain rollup {code} not found")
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


def new_rolling_domain_rollup_coordinator(
    store: RollingDomainRollupStore,
    clock: Clock,
    flags: Registry,
) -> RollingDomainRollupCoordinator:
    return RollingDomainRollupCoordinator(
        store=store,
        validator=default_rolling_domain_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_domain_rollup_engine(flags),
    )


def classify_rolling_domain_rollup(score: float) -> str:
    """Names the band a rolling domain rollup score falls in."""
    if score < 71.2:
        return "low"
    if score < 93.6:
        return "critical"
    return "watch"


def probe_rolling_domain_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-domain-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
