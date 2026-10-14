"""Incident estimates: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class IncidentEstimateStatus(StrEnum):
    """Where a incident estimate is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class IncidentEstimate:
    """A incident estimate. Its code is unique within a tenant."""

    code: str
    name: str
    maximum: float
    phone: str
    title: str
    ratio: float
    region: str
    null_ratio: float
    status: IncidentEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentEstimateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: IncidentEstimateStatus) -> bool:
        match self.status:
            case IncidentEstimateStatus.DRAFT:
                return next_ == IncidentEstimateStatus.PENDING
            case IncidentEstimateStatus.PENDING:
                match next_:
                    case IncidentEstimateStatus.ACTIVE | IncidentEstimateStatus.SUSPENDED:
                        return True
                return False
            case IncidentEstimateStatus.ACTIVE:
                return next_ == IncidentEstimateStatus.SUSPENDED
            case IncidentEstimateStatus.SUSPENDED:
                match next_:
                    case IncidentEstimateStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: IncidentEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_total(self) -> float:
        return round(self.null_ratio - self.maximum, 2)

    def copy(self) -> IncidentEstimate:
        return IncidentEstimate(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            phone=self.phone,
            title=self.title,
            ratio=self.ratio,
            region=self.region,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_incident_estimate(code: str, name: str) -> IncidentEstimate:
    """Starts a incident estimate in status draft."""
    return IncidentEstimate(
        code=code,
        name=name,
        maximum=0.0,
        phone="",
        title="",
        ratio=0.0,
        region="",
        null_ratio=0.0,
        status=IncidentEstimateStatus.DRAFT,
    )


class IncidentEstimateRule(Protocol):
    """A rule a incident estimate must pass. Check returns its problems, or none."""

    def check(self, item: IncidentEstimate) -> list[str]: ...


@dataclass
class IncidentEstimateRatioRangeRule:
    min: float
    max: float

    def check(self, item: IncidentEstimate) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IncidentEstimateCodeLengthRule:
    max_length: int

    def check(self, item: IncidentEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentEstimateNameLengthRule:
    max_length: int

    def check(self, item: IncidentEstimate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentEstimateRequiredPhoneRule:
    message: str

    def check(self, item: IncidentEstimate) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentEstimateRequiredTitleRule:
    message: str

    def check(self, item: IncidentEstimate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentEstimateValidator:
    """Runs every rule of a incident estimate."""

    rules: list[IncidentEstimateRule]

    def validate(self, item: IncidentEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IncidentEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_estimate_validator() -> IncidentEstimateValidator:
    return IncidentEstimateValidator(
        rules=[IncidentEstimateRatioRangeRule(min=2.5, max=305.4), IncidentEstimateCodeLengthRule(max_length=255), IncidentEstimateNameLengthRule(max_length=16), IncidentEstimateRequiredPhoneRule(message="incident estimate needs a value"), IncidentEstimateRequiredTitleRule(message="incident estimate needs this field")],
    )


class IncidentEstimateStore(Protocol):
    """Keeps incident estimates by code."""

    def find(self, code: str) -> IncidentEstimate | None: ...

    def save(self, item: IncidentEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentEstimate]: ...


@dataclass
class MemoryIncidentEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentEstimate]
    order: list[str]

    def find(self, code: str) -> IncidentEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentEstimate) -> None:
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

    def list(self) -> list[IncidentEstimate]:
        out: list[IncidentEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_estimate_store() -> IncidentEstimateStore:
    return MemoryIncidentEstimateStore(items={}, order=[])


@dataclass
class CachedIncidentEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentEstimateStore
    entries: dict[str, IncidentEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentEstimate]:
        return self.inner.list()


def new_cached_incident_estimate_store(
    inner: MemoryIncidentEstimateStore,
    ttl: int,
    clock: Clock,
) -> IncidentEstimateStore:
    return CachedIncidentEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentEstimateQuery:
    """Selects incident estimates. Empty fields match all."""

    region: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentEstimate) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentEstimate]) -> list[IncidentEstimate]:
        matched: list[IncidentEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_estimates(store: IncidentEstimateStore, query: IncidentEstimateQuery) -> list[IncidentEstimate]:
    return query.apply(store.list())


@dataclass
class IncidentEstimateView:
    """How screens and exports show a incident estimate."""

    code: str
    name: str
    maximum: str
    phone_text: str
    title: str
    ratio: str
    region_text: str
    null_ratio: str
    status_label: str


def to_incident_estimate_view(item: IncidentEstimate) -> IncidentEstimateView:
    return IncidentEstimateView(
        code=item.code,
        name=truncate(item.name, 120),
        maximum=format(item.maximum, ".2f"),
        phone_text=item.phone,
        title=item.title,
        ratio=format(item.ratio, ".2f"),
        region_text=item.region,
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_incident_estimate_views(items: list[IncidentEstimate]) -> list[IncidentEstimateView]:
    views: list[IncidentEstimateView] = []
    for item in items:
        views.append(to_incident_estimate_view(item))
    return views


def sum_incident_estimate_view(view: IncidentEstimateView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_ratio = float(view.ratio)
    parsed_null_ratio = float(view.null_ratio)
    return parsed_maximum + parsed_ratio + parsed_null_ratio


@dataclass
class IncidentEstimateCoordinator:
    """Moves incident estimates through their life cycle and keeps a journal of what it did."""

    store: IncidentEstimateStore
    validator: IncidentEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(IncidentEstimateStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IncidentEstimateStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_incident_estimate_coordinator(store: IncidentEstimateStore, clock: Clock) -> IncidentEstimateCoordinator:
    return IncidentEstimateCoordinator(
        store=store,
        validator=default_incident_estimate_validator(),
        clock=clock,
        journal=[],
    )


def incident_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def incident_estimate_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def incident_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.42
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_incident_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("incident-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
