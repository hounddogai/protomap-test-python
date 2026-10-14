"""Regional topic requests: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.schema_agreement.scheduled_schema_agreement import ScheduledSchemaAgreement
from acme_data.domains.streaming.schema.schema_agreement.seasonal_schema_metric import seasonal_schema_metric_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class RegionalTopicRequestStatus(StrEnum):
    """Where a regional topic request is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalTopicRequest:
    """A regional topic request as the topic team keeps it."""

    code: str
    name: str
    margin: float
    capacity: int
    visible: bool
    status: RegionalTopicRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalTopicRequestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalTopicRequestStatus) -> bool:
        match self.status:
            case RegionalTopicRequestStatus.PROPOSED:
                return next_ == RegionalTopicRequestStatus.APPROVED or next_ == RegionalTopicRequestStatus.REJECTED
            case RegionalTopicRequestStatus.APPROVED:
                return next_ == RegionalTopicRequestStatus.REJECTED
            case RegionalTopicRequestStatus.REJECTED:
                return next_ == RegionalTopicRequestStatus.WITHDRAWN
        return False

    def move_to(self, next_: RegionalTopicRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional topic request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional topic request'} {self.code}"

    def projected_total(self) -> float:
        return round(self.margin + float(self.capacity), 2)

    def copy(self) -> RegionalTopicRequest:
        return RegionalTopicRequest(
            code=self.code,
            name=self.name,
            margin=self.margin,
            capacity=self.capacity,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_topic_request(code: str, name: str) -> RegionalTopicRequest:
    """Starts a regional topic request in status proposed."""
    return RegionalTopicRequest(
        code=code,
        name=name,
        margin=0.0,
        capacity=0,
        visible=False,
        status=RegionalTopicRequestStatus.PROPOSED,
    )


class RegionalTopicRequestRule(Protocol):
    """A rule a regional topic request must pass. Check returns its problems, or none."""

    def check(self, item: RegionalTopicRequest) -> list[str]: ...


@dataclass
class RegionalTopicRequestNameLengthRule:
    max_length: int

    def check(self, item: RegionalTopicRequest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalTopicRequestCapacityRangeRule:
    min: int
    max: int

    def check(self, item: RegionalTopicRequest) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalTopicRequestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalTopicRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class RegionalTopicRequestCodePrefixRule:
    prefix: str

    def check(self, item: RegionalTopicRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalTopicRequestValidator:
    """Runs every rule of a regional topic request."""

    rules: list[RegionalTopicRequestRule]

    def validate(self, item: RegionalTopicRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalTopicRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalTopicRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_topic_request_validator() -> RegionalTopicRequestValidator:
    return RegionalTopicRequestValidator(
        rules=[RegionalTopicRequestNameLengthRule(max_length=86400), RegionalTopicRequestCapacityRangeRule(min=16, max=3600), RegionalTopicRequestAllowedCodeRule(allowed=["primary", "adaptive", "legacy"]), RegionalTopicRequestCodePrefixRule(prefix="X")],
    )


class RegionalTopicRequestStore(Protocol):
    """Keeps regional topic requests by code."""

    def find(self, code: str) -> RegionalTopicRequest | None: ...

    def save(self, item: RegionalTopicRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalTopicRequest]: ...


@dataclass
class MemoryRegionalTopicRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalTopicRequest]
    order: list[str]

    def find(self, code: str) -> RegionalTopicRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalTopicRequest) -> None:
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

    def list(self) -> list[RegionalTopicRequest]:
        out: list[RegionalTopicRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_topic_request_store() -> RegionalTopicRequestStore:
    return MemoryRegionalTopicRequestStore(items={}, order=[])


@dataclass
class CachedRegionalTopicRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalTopicRequestStore
    entries: dict[str, RegionalTopicRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalTopicRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalTopicRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalTopicRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalTopicRequest]:
        return self.inner.list()


def new_cached_regional_topic_request_store(
    inner: MemoryRegionalTopicRequestStore,
    ttl: int,
    clock: Clock,
) -> RegionalTopicRequestStore:
    return CachedRegionalTopicRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalTopicRequestQuery:
    """Selects regional topic requests. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalTopicRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalTopicRequest]) -> list[RegionalTopicRequest]:
        matched: list[RegionalTopicRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_topic_requests(
    store: RegionalTopicRequestStore,
    query: RegionalTopicRequestQuery,
) -> list[RegionalTopicRequest]:
    return query.apply(store.list())


class RegionalTopicRequestAdjuster(Protocol):
    """One step of the regional topic request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalTopicRequest, value: float) -> float: ...


@dataclass
class TieredRegionalTopicRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalTopicRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRegionalTopicRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalTopicRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameRegionalTopicRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RegionalTopicRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalTopicRequestMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: RegionalTopicRequest, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class CapRegionalTopicRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalTopicRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalTopicRequestEngine:
    """Runs the regional topic request steps in order and keeps a trace of each."""

    steps: list[RegionalTopicRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalTopicRequest) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalTopicRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_topic_request_engine(flags: Registry) -> RegionalTopicRequestEngine:
    return RegionalTopicRequestEngine(
        steps=[TieredRegionalTopicRequestAdjuster(bounds=[1899.0, 9175.0], rates=[1.2, 1.17]), FlaggedRegionalTopicRequestAdjuster(flags=flags, flag="regional-topic-request-legacy", percent=5.3), NameRegionalTopicRequestAdjuster(factors={"south": 1.19, "retail": 1.26, "online": 1.28}), RegionalTopicRequestMarginOffsetAdjuster(weight=0.6), CapRegionalTopicRequestAdjuster(cap=35018.0)],
        trace=[],
        floor=1.6,
        ceiling=78267.9,
    )


@dataclass
class RegionalTopicRequestView:
    """How screens and exports show a regional topic request."""

    code_text: str
    name: str
    margin: str
    capacity: str
    visible: str
    status_label: str


def to_regional_topic_request_view(item: RegionalTopicRequest) -> RegionalTopicRequestView:
    return RegionalTopicRequestView(
        code_text=item.code,
        name=truncate(item.name, 64),
        margin=format(item.margin, ".2f"),
        capacity=str(item.capacity),
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_regional_topic_request_views(items: list[RegionalTopicRequest]) -> list[RegionalTopicRequestView]:
    views: list[RegionalTopicRequestView] = []
    for item in items:
        views.append(to_regional_topic_request_view(item))
    return views


def sum_regional_topic_request_view(view: RegionalTopicRequestView) -> float:
    parsed_margin = float(view.margin)
    parsed_capacity = int(view.capacity)
    return parsed_margin + float(parsed_capacity)


@dataclass
class RegionalTopicRequestDesk:
    """Moves regional topic requests through their life cycle and keeps a journal of what it did."""

    store: RegionalTopicRequestStore
    validator: RegionalTopicRequestValidator
    clock: Clock
    journal: list[str]
    engine: RegionalTopicRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional topic request {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalTopicRequestStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional topic request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalTopicRequestStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional topic request {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_regional_topic_request_desk(
    store: RegionalTopicRequestStore,
    clock: Clock,
    flags: Registry,
) -> RegionalTopicRequestDesk:
    return RegionalTopicRequestDesk(
        store=store,
        validator=default_regional_topic_request_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_topic_request_engine(flags),
    )


def regional_topic_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_topic_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70233.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70233.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_scheduled_schema_agreements_for_request(items: list[ScheduledSchemaAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_regional_topic_requests_from_agreement(
    items: list[ScheduledSchemaAgreement],
) -> list[RegionalTopicRequest]:
    out: list[RegionalTopicRequest] = []
    for item in items:
        derived = new_regional_topic_request(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_regional_topic_request(item: RegionalTopicRequest) -> float:
    return seasonal_schema_metric_weight(1, True)
