"""Strict join path thresholds: the record, its validation rules, stores, calculation, views, workflow, and policies.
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
from acme_data.kit.text import normalize, truncate


class StrictJoinPathThresholdStatus(StrEnum):
    """Where a strict join path threshold is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictJoinPathThreshold:
    """A strict join path threshold. Its code is unique within a tenant."""

    code: str
    title: str
    timezone: str
    contact_email: str
    maximum: float
    locale: str
    updated_at: int
    model_id: str
    priority: int
    version: int
    status: StrictJoinPathThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictJoinPathThresholdStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictJoinPathThresholdStatus) -> bool:
        match self.status:
            case StrictJoinPathThresholdStatus.DRAFT:
                match next_:
                    case StrictJoinPathThresholdStatus.PENDING | StrictJoinPathThresholdStatus.CLOSED:
                        return True
                return False
            case StrictJoinPathThresholdStatus.PENDING:
                return next_ == StrictJoinPathThresholdStatus.ACTIVE
            case StrictJoinPathThresholdStatus.ACTIVE:
                match next_:
                    case StrictJoinPathThresholdStatus.SUSPENDED | StrictJoinPathThresholdStatus.CLOSED:
                        return True
                return False
            case StrictJoinPathThresholdStatus.SUSPENDED:
                return next_ == StrictJoinPathThresholdStatus.CLOSED
        return False

    def move_to(self, next_: StrictJoinPathThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict join path threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_volume(self) -> float:
        return round(float(self.version) + self.maximum, 2)

    def copy(self) -> StrictJoinPathThreshold:
        return StrictJoinPathThreshold(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            contact_email=self.contact_email,
            maximum=self.maximum,
            locale=self.locale,
            updated_at=self.updated_at,
            model_id=self.model_id,
            priority=self.priority,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_strict_join_path_threshold(code: str, title: str) -> StrictJoinPathThreshold:
    """Starts a strict join path threshold in status draft."""
    return StrictJoinPathThreshold(
        code=code,
        title=title,
        timezone="",
        contact_email="",
        maximum=0.0,
        locale="",
        updated_at=0,
        model_id="",
        priority=0,
        version=0,
        status=StrictJoinPathThresholdStatus.DRAFT,
    )


class StrictJoinPathThresholdRule(Protocol):
    """A rule a strict join path threshold must pass. Check returns its problems, or none."""

    def check(self, item: StrictJoinPathThreshold) -> list[str]: ...


@dataclass
class StrictJoinPathThresholdTimezoneLengthRule:
    max_length: int

    def check(self, item: StrictJoinPathThreshold) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictJoinPathThresholdUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictJoinPathThreshold) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class StrictJoinPathThresholdAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StrictJoinPathThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class StrictJoinPathThresholdRequiredContactEmailRule:
    message: str

    def check(self, item: StrictJoinPathThreshold) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictJoinPathThresholdRequiredCodeRule:
    message: str

    def check(self, item: StrictJoinPathThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictJoinPathThresholdValidator:
    """Runs every rule of a strict join path threshold."""

    rules: list[StrictJoinPathThresholdRule]

    def validate(self, item: StrictJoinPathThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictJoinPathThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictJoinPathThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_join_path_threshold_validator() -> StrictJoinPathThresholdValidator:
    return StrictJoinPathThresholdValidator(
        rules=[StrictJoinPathThresholdTimezoneLengthRule(max_length=64), StrictJoinPathThresholdUpdatedAtRangeRule(min=16, max=3600), StrictJoinPathThresholdAllowedCodeRule(allowed=[]), StrictJoinPathThresholdRequiredContactEmailRule(message="strict join path threshold needs an entry"), StrictJoinPathThresholdRequiredCodeRule(message="strict join path threshold needs a value")],
    )


class StrictJoinPathThresholdStore(Protocol):
    """Keeps strict join path thresholds by code."""

    def find(self, code: str) -> StrictJoinPathThreshold | None: ...

    def save(self, item: StrictJoinPathThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictJoinPathThreshold]: ...


@dataclass
class MemoryStrictJoinPathThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictJoinPathThreshold]
    order: list[str]

    def find(self, code: str) -> StrictJoinPathThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictJoinPathThreshold) -> None:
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

    def list(self) -> list[StrictJoinPathThreshold]:
        out: list[StrictJoinPathThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_join_path_threshold_store() -> StrictJoinPathThresholdStore:
    return MemoryStrictJoinPathThresholdStore(items={}, order=[])


@dataclass
class CachedStrictJoinPathThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictJoinPathThresholdStore
    entries: dict[str, StrictJoinPathThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictJoinPathThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictJoinPathThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictJoinPathThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictJoinPathThreshold]:
        return self.inner.list()


def new_cached_strict_join_path_threshold_store(
    inner: MemoryStrictJoinPathThresholdStore,
    ttl: int,
    clock: Clock,
) -> StrictJoinPathThresholdStore:
    return CachedStrictJoinPathThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictJoinPathThresholdQuery:
    """Selects strict join path thresholds. Empty fields match all."""

    locale: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictJoinPathThreshold) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictJoinPathThreshold]) -> list[StrictJoinPathThreshold]:
        matched: list[StrictJoinPathThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_join_path_thresholds(
    store: StrictJoinPathThresholdStore,
    query: StrictJoinPathThresholdQuery,
) -> list[StrictJoinPathThreshold]:
    return query.apply(store.list())


class StrictJoinPathThresholdAdjuster(Protocol):
    """One step of the strict join path threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictJoinPathThreshold, value: float) -> float: ...


@dataclass
class PercentStrictJoinPathThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictJoinPathThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStrictJoinPathThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictJoinPathThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapStrictJoinPathThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictJoinPathThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictJoinPathThresholdEngine:
    """Runs the strict join path threshold steps in order and keeps a trace of each."""

    steps: list[StrictJoinPathThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictJoinPathThreshold) -> float:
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

    def evaluate_all(self, items: list[StrictJoinPathThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_join_path_threshold_engine() -> StrictJoinPathThresholdEngine:
    return StrictJoinPathThresholdEngine(
        steps=[PercentStrictJoinPathThresholdAdjuster(percent=25.0), RoundingStrictJoinPathThresholdAdjuster(step=0.05), CapStrictJoinPathThresholdAdjuster(cap=24939.0)],
        trace=[],
        floor=3.6,
        ceiling=16347.3,
    )


@dataclass
class StrictJoinPathThresholdView:
    """How screens and exports show a strict join path threshold."""

    code_text: str
    title: str
    timezone: str
    contact_email: str
    maximum: str
    locale_text: str
    updated_at_text: str
    model_id_text: str
    priority: str
    version: str
    status_label: str


def to_strict_join_path_threshold_view(item: StrictJoinPathThreshold) -> StrictJoinPathThresholdView:
    return StrictJoinPathThresholdView(
        code_text=truncate(item.code, 120),
        title=item.title,
        timezone=item.timezone,
        contact_email=item.contact_email,
        maximum=format(item.maximum, ".2f"),
        locale_text=truncate(item.locale, 64),
        updated_at_text=str(item.updated_at),
        model_id_text=item.model_id,
        priority=str(item.priority),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_strict_join_path_threshold_views(items: list[StrictJoinPathThreshold]) -> list[StrictJoinPathThresholdView]:
    views: list[StrictJoinPathThresholdView] = []
    for item in items:
        views.append(to_strict_join_path_threshold_view(item))
    return views


def sum_strict_join_path_threshold_view(view: StrictJoinPathThresholdView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_updated_at = int(view.updated_at_text)
    parsed_priority = int(view.priority)
    return parsed_maximum + float(parsed_updated_at) + float(parsed_priority)


@dataclass
class StrictJoinPathThresholdService:
    """Moves strict join path thresholds through their life cycle and keeps a journal of what it did."""

    store: StrictJoinPathThresholdStore
    validator: StrictJoinPathThresholdValidator
    clock: Clock
    journal: list[str]
    engine: StrictJoinPathThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict join path threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictJoinPathThresholdStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict join path threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictJoinPathThresholdStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict join path threshold {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_strict_join_path_threshold_service(
    store: StrictJoinPathThresholdStore,
    clock: Clock,
) -> StrictJoinPathThresholdService:
    return StrictJoinPathThresholdService(
        store=store,
        validator=default_strict_join_path_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_join_path_threshold_engine(),
    )


def strict_join_path_threshold_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_strict_join_path_threshold_code(code: str) -> str:
    """Puts a strict join path threshold code in its canonical SJPT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SJPT-"):
        return clean
    return f"SJPT-{clean.replace(' ', '-')}"


def probe_strict_join_path_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-join-path-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
