"""Fallback variant requests: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.window.analysis_batch import normalize_analysis_batch_code
from acme_data.domains.experimentation.analysis.window.analysis_window import AnalysisWindow
from acme_data.domains.experimentation.experiment.window.legacy_experiment_window import LegacyExperimentWindow
from acme_data.domains.experimentation.experiment.window.weighted_experiment_tier import (
    normalize_weighted_experiment_tier_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackVariantRequestStatus(StrEnum):
    """Where a fallback variant request is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackVariantRequest:
    """A fallback variant request. Its code is unique within a tenant."""

    code: str
    title: str
    tags: list[str]
    category: str
    source: str
    name: str
    timezone: str
    null_ratio: float
    priority: int
    discount: float
    quantity: int
    status: FallbackVariantRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackVariantRequestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackVariantRequestStatus) -> bool:
        match self.status:
            case FallbackVariantRequestStatus.CREATED:
                match next_:
                    case FallbackVariantRequestStatus.PUBLISHED:
                        return True
                return False
            case FallbackVariantRequestStatus.VALIDATED:
                match next_:
                    case FallbackVariantRequestStatus.PUBLISHED | FallbackVariantRequestStatus.RETIRED:
                        return True
                return False
            case FallbackVariantRequestStatus.PUBLISHED:
                return next_ == FallbackVariantRequestStatus.RETIRED
        return False

    def move_to(self, next_: FallbackVariantRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback variant request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(self.null_ratio + float(self.priority), 2)

    def copy(self) -> FallbackVariantRequest:
        return FallbackVariantRequest(
            code=self.code,
            title=self.title,
            tags=self.tags,
            category=self.category,
            source=self.source,
            name=self.name,
            timezone=self.timezone,
            null_ratio=self.null_ratio,
            priority=self.priority,
            discount=self.discount,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_fallback_variant_request(code: str, title: str) -> FallbackVariantRequest:
    """Starts a fallback variant request in status created."""
    return FallbackVariantRequest(
        code=code,
        title=title,
        tags=[],
        category="",
        source="",
        name="",
        timezone="",
        null_ratio=0.0,
        priority=0,
        discount=0.0,
        quantity=0,
        status=FallbackVariantRequestStatus.CREATED,
    )


class FallbackVariantRequestRule(Protocol):
    """A rule a fallback variant request must pass. Check returns its problems, or none."""

    def check(self, item: FallbackVariantRequest) -> list[str]: ...


@dataclass
class FallbackVariantRequestNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: FallbackVariantRequest) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackVariantRequestTitleLengthRule:
    max_length: int

    def check(self, item: FallbackVariantRequest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackVariantRequestCategoryLengthRule:
    max_length: int

    def check(self, item: FallbackVariantRequest) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackVariantRequestRequiredCategoryRule:
    message: str

    def check(self, item: FallbackVariantRequest) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackVariantRequestCodePrefixRule:
    prefix: str

    def check(self, item: FallbackVariantRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackVariantRequestValidator:
    """Runs every rule of a fallback variant request."""

    rules: list[FallbackVariantRequestRule]

    def validate(self, item: FallbackVariantRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackVariantRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackVariantRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_variant_request_validator() -> FallbackVariantRequestValidator:
    return FallbackVariantRequestValidator(
        rules=[FallbackVariantRequestNullRatioRangeRule(min=7.6, max=362.7), FallbackVariantRequestTitleLengthRule(max_length=32), FallbackVariantRequestCategoryLengthRule(max_length=32), FallbackVariantRequestRequiredCategoryRule(message="fallback variant request needs this field"), FallbackVariantRequestCodePrefixRule(prefix="Q")],
    )


class FallbackVariantRequestStore(Protocol):
    """Keeps fallback variant requests by code."""

    def find(self, code: str) -> FallbackVariantRequest | None: ...

    def save(self, item: FallbackVariantRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackVariantRequest]: ...


@dataclass
class MemoryFallbackVariantRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackVariantRequest]
    order: list[str]

    def find(self, code: str) -> FallbackVariantRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackVariantRequest) -> None:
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

    def list(self) -> list[FallbackVariantRequest]:
        out: list[FallbackVariantRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_variant_request_store() -> FallbackVariantRequestStore:
    return MemoryFallbackVariantRequestStore(items={}, order=[])


@dataclass
class CachedFallbackVariantRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackVariantRequestStore
    entries: dict[str, FallbackVariantRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackVariantRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackVariantRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackVariantRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackVariantRequest]:
        return self.inner.list()


def new_cached_fallback_variant_request_store(
    inner: MemoryFallbackVariantRequestStore,
    ttl: int,
    clock: Clock,
) -> FallbackVariantRequestStore:
    return CachedFallbackVariantRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackVariantRequestQuery:
    """Selects fallback variant requests. Empty fields match all."""

    category: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackVariantRequest) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackVariantRequest]) -> list[FallbackVariantRequest]:
        matched: list[FallbackVariantRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_variant_requests(
    store: FallbackVariantRequestStore,
    query: FallbackVariantRequestQuery,
) -> list[FallbackVariantRequest]:
    return query.apply(store.list())


class FallbackVariantRequestModifier(Protocol):
    """One step of the fallback variant request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackVariantRequest, value: float) -> float: ...


@dataclass
class PercentFallbackVariantRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackVariantRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackVariantRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackVariantRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackVariantRequestNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: FallbackVariantRequest, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class TieredFallbackVariantRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackVariantRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackVariantRequestEngine:
    """Runs the fallback variant request steps in order and keeps a trace of each."""

    steps: list[FallbackVariantRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackVariantRequest) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[FallbackVariantRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_variant_request_engine() -> FallbackVariantRequestEngine:
    return FallbackVariantRequestEngine(
        steps=[PercentFallbackVariantRequestAdjuster(percent=21.5), CapFallbackVariantRequestAdjuster(cap=49536.0), FallbackVariantRequestNullRatioOffsetAdjuster(weight=0.12), TieredFallbackVariantRequestAdjuster(bounds=[2407.0, 8088.0], rates=[1.02, 1.15])],
        trace=[],
        floor=1.0,
        ceiling=63507.4,
    )


@dataclass
class FallbackVariantRequestView:
    """How screens and exports show a fallback variant request."""

    code_text: str
    title: str
    category: str
    source_text: str
    name: str
    timezone: str
    null_ratio: str
    priority: str
    discount: str
    quantity: str
    status_label: str


def to_fallback_variant_request_view(item: FallbackVariantRequest) -> FallbackVariantRequestView:
    return FallbackVariantRequestView(
        code_text=item.code,
        title=truncate(item.title, 64),
        category=item.category,
        source_text=item.source,
        name=item.name,
        timezone=item.timezone,
        null_ratio=format(item.null_ratio, ".2f"),
        priority=str(item.priority),
        discount=format(item.discount, ".2f"),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_variant_request_views(items: list[FallbackVariantRequest]) -> list[FallbackVariantRequestView]:
    views: list[FallbackVariantRequestView] = []
    for item in items:
        views.append(to_fallback_variant_request_view(item))
    return views


def sum_fallback_variant_request_view(view: FallbackVariantRequestView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_priority = int(view.priority)
    parsed_discount = float(view.discount)
    return parsed_null_ratio + float(parsed_priority) + parsed_discount


@dataclass
class FallbackVariantRequestDesk:
    """Moves fallback variant requests through their life cycle and keeps a journal of what it did."""

    store: FallbackVariantRequestStore
    validator: FallbackVariantRequestValidator
    clock: Clock
    journal: list[str]
    engine: FallbackVariantRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback variant request {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackVariantRequestStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback variant request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackVariantRequestStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback variant request {code} not found")
        result = self.engine.price(item)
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


def new_fallback_variant_request_desk(
    store: FallbackVariantRequestStore,
    clock: Clock,
) -> FallbackVariantRequestDesk:
    return FallbackVariantRequestDesk(
        store=store,
        validator=default_fallback_variant_request_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_variant_request_engine(),
    )


def fallback_variant_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_variant_request_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def fallback_variant_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74912.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74912.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_fallback_variant_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-variant-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_analysis_windows_for_request(items: list[AnalysisWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_fallback_variant_requests_from_window(items: list[AnalysisWindow]) -> list[FallbackVariantRequest]:
    out: list[FallbackVariantRequest] = []
    for item in items:
        derived = new_fallback_variant_request(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def summarize_fallback_variant_request(item: FallbackVariantRequest) -> str:
    return normalize_analysis_batch_code(item.code)


def summarize_legacy_experiment_windows_for_request(items: list[LegacyExperimentWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_fallback_variant_requests_from_window_extra(
    items: list[LegacyExperimentWindow],
) -> list[FallbackVariantRequest]:
    out: list[FallbackVariantRequest] = []
    for item in items:
        derived = new_fallback_variant_request(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def summarize_fallback_variant_request_extra(item: FallbackVariantRequest) -> str:
    return normalize_weighted_experiment_tier_code(item.code)
