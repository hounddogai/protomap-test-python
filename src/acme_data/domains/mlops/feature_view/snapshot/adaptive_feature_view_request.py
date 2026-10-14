"""Adaptive feature view requests: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveFeatureViewRequestStatus(StrEnum):
    """Where a adaptive feature view request is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveFeatureViewRequest:
    """A adaptive feature view request as the feature view team keeps it."""

    code: str
    name: str
    watermark: int
    source: str
    column: str
    dataset_id: str
    status: AdaptiveFeatureViewRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveFeatureViewRequestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveFeatureViewRequestStatus) -> bool:
        match self.status:
            case AdaptiveFeatureViewRequestStatus.DRAFT:
                return next_ == AdaptiveFeatureViewRequestStatus.PENDING or next_ == AdaptiveFeatureViewRequestStatus.CLOSED
            case AdaptiveFeatureViewRequestStatus.PENDING:
                return next_ == AdaptiveFeatureViewRequestStatus.ACTIVE
            case AdaptiveFeatureViewRequestStatus.ACTIVE:
                return next_ == AdaptiveFeatureViewRequestStatus.SUSPENDED or next_ == AdaptiveFeatureViewRequestStatus.CLOSED
            case AdaptiveFeatureViewRequestStatus.SUSPENDED:
                match next_:
                    case AdaptiveFeatureViewRequestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveFeatureViewRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive feature view request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive feature view request'} {self.code}"

    def measured_value(self) -> float:
        return float(self.watermark)

    def copy(self) -> AdaptiveFeatureViewRequest:
        return AdaptiveFeatureViewRequest(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            source=self.source,
            column=self.column,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_adaptive_feature_view_request(code: str, name: str) -> AdaptiveFeatureViewRequest:
    """Starts a adaptive feature view request in status draft."""
    return AdaptiveFeatureViewRequest(
        code=code,
        name=name,
        watermark=0,
        source="",
        column="",
        dataset_id="",
        status=AdaptiveFeatureViewRequestStatus.DRAFT,
    )


class AdaptiveFeatureViewRequestRule(Protocol):
    """A rule a adaptive feature view request must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveFeatureViewRequest) -> list[str]: ...


@dataclass
class AdaptiveFeatureViewRequestCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveFeatureViewRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveFeatureViewRequestRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveFeatureViewRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveFeatureViewRequestCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveFeatureViewRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveFeatureViewRequestColumnLengthRule:
    max_length: int

    def check(self, item: AdaptiveFeatureViewRequest) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveFeatureViewRequestSourceLengthRule:
    max_length: int

    def check(self, item: AdaptiveFeatureViewRequest) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveFeatureViewRequestNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveFeatureViewRequest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveFeatureViewRequestValidator:
    """Runs every rule of a adaptive feature view request."""

    rules: list[AdaptiveFeatureViewRequestRule]

    def validate(self, item: AdaptiveFeatureViewRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveFeatureViewRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveFeatureViewRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_feature_view_request_validator() -> AdaptiveFeatureViewRequestValidator:
    return AdaptiveFeatureViewRequestValidator(
        rules=[AdaptiveFeatureViewRequestCodePrefixRule(prefix="OPS"), AdaptiveFeatureViewRequestRequiredCodeRule(message="adaptive feature view request needs a value"), AdaptiveFeatureViewRequestCodeLengthRule(max_length=1000), AdaptiveFeatureViewRequestColumnLengthRule(max_length=16), AdaptiveFeatureViewRequestSourceLengthRule(max_length=1000), AdaptiveFeatureViewRequestNameLengthRule(max_length=3600)],
    )


class AdaptiveFeatureViewRequestStore(Protocol):
    """Keeps adaptive feature view requests by code."""

    def find(self, code: str) -> AdaptiveFeatureViewRequest | None: ...

    def save(self, item: AdaptiveFeatureViewRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveFeatureViewRequest]: ...


@dataclass
class MemoryAdaptiveFeatureViewRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveFeatureViewRequest]
    order: list[str]

    def find(self, code: str) -> AdaptiveFeatureViewRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveFeatureViewRequest) -> None:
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

    def list(self) -> list[AdaptiveFeatureViewRequest]:
        out: list[AdaptiveFeatureViewRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_feature_view_request_store() -> AdaptiveFeatureViewRequestStore:
    return MemoryAdaptiveFeatureViewRequestStore(items={}, order=[])


@dataclass
class CachedAdaptiveFeatureViewRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveFeatureViewRequestStore
    entries: dict[str, AdaptiveFeatureViewRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveFeatureViewRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveFeatureViewRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveFeatureViewRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveFeatureViewRequest]:
        return self.inner.list()


def new_cached_adaptive_feature_view_request_store(
    inner: MemoryAdaptiveFeatureViewRequestStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveFeatureViewRequestStore:
    return CachedAdaptiveFeatureViewRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveFeatureViewRequestQuery:
    """Selects adaptive feature view requests. Empty fields match all."""

    source: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveFeatureViewRequest) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveFeatureViewRequest]) -> list[AdaptiveFeatureViewRequest]:
        matched: list[AdaptiveFeatureViewRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_feature_view_requests(
    store: AdaptiveFeatureViewRequestStore,
    query: AdaptiveFeatureViewRequestQuery,
) -> list[AdaptiveFeatureViewRequest]:
    return query.apply(store.list())


class AdaptiveFeatureViewRequestModifier(Protocol):
    """One step of the adaptive feature view request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveFeatureViewRequest, value: float) -> float: ...


@dataclass
class SourceAdaptiveFeatureViewRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: AdaptiveFeatureViewRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapAdaptiveFeatureViewRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveFeatureViewRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAdaptiveFeatureViewRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveFeatureViewRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentAdaptiveFeatureViewRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveFeatureViewRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedAdaptiveFeatureViewRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveFeatureViewRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveFeatureViewRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveFeatureViewRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveFeatureViewRequestEngine:
    """Runs the adaptive feature view request steps in order and keeps a trace of each."""

    steps: list[AdaptiveFeatureViewRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveFeatureViewRequest) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveFeatureViewRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_feature_view_request_engine(flags: Registry) -> AdaptiveFeatureViewRequestEngine:
    return AdaptiveFeatureViewRequestEngine(
        steps=[SourceAdaptiveFeatureViewRequestAdjuster(factors={"north": 1.28}), CapAdaptiveFeatureViewRequestAdjuster(cap=2869.0), TieredAdaptiveFeatureViewRequestAdjuster(bounds=[3919.0, 7468.0, 8306.0], rates=[0.96, 1.07, 0.99]), PercentAdaptiveFeatureViewRequestAdjuster(percent=-22.5), FlaggedAdaptiveFeatureViewRequestAdjuster(flags=flags, flag="adaptive-feature-view-request-adaptive", percent=-1.8), RoundingAdaptiveFeatureViewRequestAdjuster(step=0.1)],
        trace=[],
        floor=1.0,
        ceiling=23737.0,
    )


@dataclass
class AdaptiveFeatureViewRequestView:
    """How screens and exports show a adaptive feature view request."""

    code_text: str
    name: str
    watermark: str
    source: str
    column: str
    dataset_id: str
    status_label: str


def to_adaptive_feature_view_request_view(item: AdaptiveFeatureViewRequest) -> AdaptiveFeatureViewRequestView:
    return AdaptiveFeatureViewRequestView(
        code_text=item.code,
        name=truncate(item.name, 64),
        watermark=str(item.watermark),
        source=item.source,
        column=item.column,
        dataset_id=truncate(item.dataset_id, 80),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_feature_view_request_views(
    items: list[AdaptiveFeatureViewRequest],
) -> list[AdaptiveFeatureViewRequestView]:
    views: list[AdaptiveFeatureViewRequestView] = []
    for item in items:
        views.append(to_adaptive_feature_view_request_view(item))
    return views


def sum_adaptive_feature_view_request_view(view: AdaptiveFeatureViewRequestView) -> float:
    parsed_watermark = int(view.watermark)
    return float(parsed_watermark)


def adaptive_feature_view_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def probe_adaptive_feature_view_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-feature-view-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
