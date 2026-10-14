"""Global masking rule requests: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalMaskingRuleRequestStatus(StrEnum):
    """Where a global masking rule request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalMaskingRuleRequest:
    """One global masking rule request, with what the planners need to act on it."""

    code: str
    label: str
    source: str
    model_id: str
    description: str
    owner_team: str
    accuracy: float
    notes: str
    ends_at: int
    dataset_id: str
    status: GlobalMaskingRuleRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalMaskingRuleRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalMaskingRuleRequestStatus) -> bool:
        match self.status:
            case GlobalMaskingRuleRequestStatus.OPEN:
                return next_ == GlobalMaskingRuleRequestStatus.REOPENED or next_ == GlobalMaskingRuleRequestStatus.ARCHIVED
            case GlobalMaskingRuleRequestStatus.IN_REVIEW:
                return next_ == GlobalMaskingRuleRequestStatus.RESOLVED or next_ == GlobalMaskingRuleRequestStatus.REOPENED
            case GlobalMaskingRuleRequestStatus.RESOLVED:
                return next_ == GlobalMaskingRuleRequestStatus.REOPENED or next_ == GlobalMaskingRuleRequestStatus.ARCHIVED
            case GlobalMaskingRuleRequestStatus.REOPENED:
                return next_ == GlobalMaskingRuleRequestStatus.ARCHIVED
        return False

    def move_to(self, next_: GlobalMaskingRuleRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global masking rule request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'global masking rule request'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.accuracy + float(self.ends_at), 2)

    def copy(self) -> GlobalMaskingRuleRequest:
        return GlobalMaskingRuleRequest(
            code=self.code,
            label=self.label,
            source=self.source,
            model_id=self.model_id,
            description=self.description,
            owner_team=self.owner_team,
            accuracy=self.accuracy,
            notes=self.notes,
            ends_at=self.ends_at,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_global_masking_rule_request(code: str, label: str) -> GlobalMaskingRuleRequest:
    """Starts a global masking rule request in status open."""
    return GlobalMaskingRuleRequest(
        code=code,
        label=label,
        source="",
        model_id="",
        description="",
        owner_team="",
        accuracy=0.0,
        notes="",
        ends_at=0,
        dataset_id="",
        status=GlobalMaskingRuleRequestStatus.OPEN,
    )


class GlobalMaskingRuleRequestRule(Protocol):
    """A rule a global masking rule request must pass. Check returns its problems, or none."""

    def check(self, item: GlobalMaskingRuleRequest) -> list[str]: ...


@dataclass
class GlobalMaskingRuleRequestRequiredSourceRule:
    message: str

    def check(self, item: GlobalMaskingRuleRequest) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalMaskingRuleRequestRequiredLabelRule:
    message: str

    def check(self, item: GlobalMaskingRuleRequest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalMaskingRuleRequestAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: GlobalMaskingRuleRequest) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalMaskingRuleRequestSourceLengthRule:
    max_length: int

    def check(self, item: GlobalMaskingRuleRequest) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalMaskingRuleRequestValidator:
    """Runs every rule of a global masking rule request."""

    rules: list[GlobalMaskingRuleRequestRule]

    def validate(self, item: GlobalMaskingRuleRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalMaskingRuleRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalMaskingRuleRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_masking_rule_request_validator() -> GlobalMaskingRuleRequestValidator:
    return GlobalMaskingRuleRequestValidator(
        rules=[GlobalMaskingRuleRequestRequiredSourceRule(message="global masking rule request needs an entry"), GlobalMaskingRuleRequestRequiredLabelRule(message="global masking rule request needs an entry"), GlobalMaskingRuleRequestAccuracyRangeRule(min=4.1, max=3566.3), GlobalMaskingRuleRequestSourceLengthRule(max_length=64)],
    )


class GlobalMaskingRuleRequestStore(Protocol):
    """Keeps global masking rule requests by code."""

    def find(self, code: str) -> GlobalMaskingRuleRequest | None: ...

    def save(self, item: GlobalMaskingRuleRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalMaskingRuleRequest]: ...


@dataclass
class MemoryGlobalMaskingRuleRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalMaskingRuleRequest]
    order: list[str]

    def find(self, code: str) -> GlobalMaskingRuleRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalMaskingRuleRequest) -> None:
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

    def list(self) -> list[GlobalMaskingRuleRequest]:
        out: list[GlobalMaskingRuleRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_masking_rule_request_store() -> GlobalMaskingRuleRequestStore:
    return MemoryGlobalMaskingRuleRequestStore(items={}, order=[])


@dataclass
class CachedGlobalMaskingRuleRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalMaskingRuleRequestStore
    entries: dict[str, GlobalMaskingRuleRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalMaskingRuleRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalMaskingRuleRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalMaskingRuleRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalMaskingRuleRequest]:
        return self.inner.list()


def new_cached_global_masking_rule_request_store(
    inner: MemoryGlobalMaskingRuleRequestStore,
    ttl: int,
    clock: Clock,
) -> GlobalMaskingRuleRequestStore:
    return CachedGlobalMaskingRuleRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalMaskingRuleRequestQuery:
    """Selects global masking rule requests. Empty fields match all."""

    source: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalMaskingRuleRequest) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalMaskingRuleRequest]) -> list[GlobalMaskingRuleRequest]:
        matched: list[GlobalMaskingRuleRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_masking_rule_requests(
    store: GlobalMaskingRuleRequestStore,
    query: GlobalMaskingRuleRequestQuery,
) -> list[GlobalMaskingRuleRequest]:
    return query.apply(store.list())


class GlobalMaskingRuleRequestFactor(Protocol):
    """One step of the global masking rule request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalMaskingRuleRequest, value: float) -> float: ...


@dataclass
class PercentGlobalMaskingRuleRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalMaskingRuleRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalMaskingRuleRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalMaskingRuleRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingGlobalMaskingRuleRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalMaskingRuleRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredGlobalMaskingRuleRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalMaskingRuleRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalMaskingRuleRequestEngine:
    """Runs the global masking rule request steps in order and keeps a trace of each."""

    steps: list[GlobalMaskingRuleRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalMaskingRuleRequest) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[GlobalMaskingRuleRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_masking_rule_request_engine() -> GlobalMaskingRuleRequestEngine:
    return GlobalMaskingRuleRequestEngine(
        steps=[PercentGlobalMaskingRuleRequestAdjuster(percent=19.3), CapGlobalMaskingRuleRequestAdjuster(cap=36066.0), RoundingGlobalMaskingRuleRequestAdjuster(step=0.25), TieredGlobalMaskingRuleRequestAdjuster(bounds=[4774.0, 6311.0], rates=[1.11, 0.95])],
        trace=[],
        floor=4.8,
        ceiling=60825.6,
    )


@dataclass
class GlobalMaskingRuleRequestView:
    """How screens and exports show a global masking rule request."""

    code: str
    label: str
    source_text: str
    model_id: str
    description: str
    owner_team_text: str
    accuracy: str
    notes: str
    ends_at: str
    dataset_id: str
    status_label: str


def to_global_masking_rule_request_view(item: GlobalMaskingRuleRequest) -> GlobalMaskingRuleRequestView:
    return GlobalMaskingRuleRequestView(
        code=item.code,
        label=item.label,
        source_text=item.source,
        model_id=item.model_id,
        description=item.description,
        owner_team_text=truncate(item.owner_team, 40),
        accuracy=format(item.accuracy, ".2f"),
        notes=item.notes,
        ends_at=str(item.ends_at),
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_global_masking_rule_request_views(
    items: list[GlobalMaskingRuleRequest],
) -> list[GlobalMaskingRuleRequestView]:
    views: list[GlobalMaskingRuleRequestView] = []
    for item in items:
        views.append(to_global_masking_rule_request_view(item))
    return views


def sum_global_masking_rule_request_view(view: GlobalMaskingRuleRequestView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_ends_at = int(view.ends_at)
    return parsed_accuracy + float(parsed_ends_at)


def global_masking_rule_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26726.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26726.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_global_masking_rule_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-masking-rule-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def global_masking_rule_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
