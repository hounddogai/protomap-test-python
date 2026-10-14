"""View variances: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class ViewVarianceStatus(StrEnum):
    """Where a view variance is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ViewVariance:
    """The record of a view variance and its current status."""

    code: str
    title: str
    channel: str
    created_at: int
    label: str
    batch_size: int
    retries: int
    contact_email: str
    status: ViewVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewVarianceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ViewVarianceStatus) -> bool:
        match self.status:
            case ViewVarianceStatus.IDLE:
                match next_:
                    case ViewVarianceStatus.WARMING | ViewVarianceStatus.STOPPED:
                        return True
                return False
            case ViewVarianceStatus.WARMING:
                return next_ == ViewVarianceStatus.DRAINING or next_ == ViewVarianceStatus.STOPPED
            case ViewVarianceStatus.READY:
                return next_ == ViewVarianceStatus.DRAINING
            case ViewVarianceStatus.DRAINING:
                return next_ == ViewVarianceStatus.STOPPED
        return False

    def move_to(self, next_: ViewVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_exposure(self) -> float:
        return round(float(self.batch_size) + float(self.retries), 2)

    def copy(self) -> ViewVariance:
        return ViewVariance(
            code=self.code,
            title=self.title,
            channel=self.channel,
            created_at=self.created_at,
            label=self.label,
            batch_size=self.batch_size,
            retries=self.retries,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_view_variance(code: str, title: str) -> ViewVariance:
    """Starts a view variance in status idle."""
    return ViewVariance(
        code=code,
        title=title,
        channel="",
        created_at=0,
        label="",
        batch_size=0,
        retries=0,
        contact_email="",
        status=ViewVarianceStatus.IDLE,
    )


class ViewVarianceRule(Protocol):
    """A rule a view variance must pass. Check returns its problems, or none."""

    def check(self, item: ViewVariance) -> list[str]: ...


@dataclass
class ViewVarianceCodeLengthRule:
    max_length: int

    def check(self, item: ViewVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewVarianceBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ViewVariance) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ViewVarianceRequiredTitleRule:
    message: str

    def check(self, item: ViewVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewVarianceCodePrefixRule:
    prefix: str

    def check(self, item: ViewVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ViewVarianceCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ViewVariance) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class ViewVarianceRequiredChannelRule:
    message: str

    def check(self, item: ViewVariance) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewVarianceValidator:
    """Runs every rule of a view variance."""

    rules: list[ViewVarianceRule]

    def validate(self, item: ViewVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ViewVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_variance_validator() -> ViewVarianceValidator:
    return ViewVarianceValidator(
        rules=[ViewVarianceCodeLengthRule(max_length=80), ViewVarianceBatchSizeRangeRule(min=32, max=86400), ViewVarianceRequiredTitleRule(message="view variance needs an entry"), ViewVarianceCodePrefixRule(prefix="ACM"), ViewVarianceCreatedAtRangeRule(min=120, max=86400), ViewVarianceRequiredChannelRule(message="view variance needs this field")],
    )


class ViewVarianceStore(Protocol):
    """Keeps view variances by code."""

    def find(self, code: str) -> ViewVariance | None: ...

    def save(self, item: ViewVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewVariance]: ...


@dataclass
class MemoryViewVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewVariance]
    order: list[str]

    def find(self, code: str) -> ViewVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewVariance) -> None:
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

    def list(self) -> list[ViewVariance]:
        out: list[ViewVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_variance_store() -> ViewVarianceStore:
    return MemoryViewVarianceStore(items={}, order=[])


@dataclass
class CachedViewVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewVarianceStore
    entries: dict[str, ViewVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewVariance]:
        return self.inner.list()


def new_cached_view_variance_store(inner: MemoryViewVarianceStore, ttl: int, clock: Clock) -> ViewVarianceStore:
    return CachedViewVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewVarianceQuery:
    """Selects view variances. Empty fields match all."""

    channel: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewVariance) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewVariance]) -> list[ViewVariance]:
        matched: list[ViewVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_variances(store: ViewVarianceStore, query: ViewVarianceQuery) -> list[ViewVariance]:
    return query.apply(store.list())


class ViewVarianceAdjuster(Protocol):
    """One step of the view variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewVariance, value: float) -> float: ...


@dataclass
class ViewVarianceRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: ViewVariance, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class MinimumViewVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedViewVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ViewVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredViewVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ViewVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ViewVarianceEngine:
    """Runs the view variance steps in order and keeps a trace of each."""

    steps: list[ViewVarianceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ViewVariance) -> float:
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

    def evaluate_all(self, items: list[ViewVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_view_variance_engine(flags: Registry) -> ViewVarianceEngine:
    return ViewVarianceEngine(
        steps=[ViewVarianceRetriesOffsetAdjuster(weight=1.19), MinimumViewVarianceAdjuster(minimum=18.6), FlaggedViewVarianceAdjuster(flags=flags, flag="view-variance-manual", percent=6.5), TieredViewVarianceAdjuster(bounds=[6611.0, 7100.0, 8371.0], rates=[0.88, 1.19, 1.03])],
        trace=[],
        floor=1.5,
        ceiling=58438.0,
    )


@dataclass
class ViewVarianceView:
    """How screens and exports show a view variance."""

    code: str
    title_text: str
    channel_text: str
    created_at: str
    label: str
    batch_size: str
    retries: str
    contact_email_text: str
    status_label: str


def to_view_variance_view(item: ViewVariance) -> ViewVarianceView:
    return ViewVarianceView(
        code=truncate(item.code, 64),
        title_text=item.title,
        channel_text=truncate(item.channel, 64),
        created_at=str(item.created_at),
        label=truncate(item.label, 64),
        batch_size=str(item.batch_size),
        retries=str(item.retries),
        contact_email_text=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_view_variance_views(items: list[ViewVariance]) -> list[ViewVarianceView]:
    views: list[ViewVarianceView] = []
    for item in items:
        views.append(to_view_variance_view(item))
    return views


def sum_view_variance_view(view: ViewVarianceView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_batch_size = int(view.batch_size)
    parsed_retries = int(view.retries)
    return float(parsed_created_at) + float(parsed_batch_size) + float(parsed_retries)


@dataclass
class ViewVarianceWorkflow:
    """Moves view variances through their life cycle and keeps a journal of what it did."""

    store: ViewVarianceStore
    validator: ViewVarianceValidator
    clock: Clock
    journal: list[str]
    engine: ViewVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(ViewVarianceStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ViewVarianceStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view variance {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_view_variance_workflow(store: ViewVarianceStore, clock: Clock, flags: Registry) -> ViewVarianceWorkflow:
    return ViewVarianceWorkflow(
        store=store,
        validator=default_view_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_view_variance_engine(flags),
    )


def classify_view_variance(score: float) -> str:
    """Names the band a view variance score falls in."""
    if score < 3.3:
        return "ok"
    if score < 15.4:
        return "watch"
    if score < 78.7:
        return "minimal"
    if score < 95.3:
        return "low"
    return "critical"


def normalize_view_variance_code(code: str) -> str:
    """Puts a view variance code in its canonical VV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VV-"):
        return clean
    return f"VV-{clean.replace(' ', '-')}"
