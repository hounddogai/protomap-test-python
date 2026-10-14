"""Fallback retention requests: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackRetentionRequestStatus(StrEnum):
    """Where a fallback retention request is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackRetentionRequest:
    """A fallback retention request as the retention team keeps it."""

    code: str
    name: str
    retries: int
    description: str
    active: bool
    status: FallbackRetentionRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackRetentionRequestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackRetentionRequestStatus) -> bool:
        match self.status:
            case FallbackRetentionRequestStatus.PROPOSED:
                return next_ == FallbackRetentionRequestStatus.APPROVED or next_ == FallbackRetentionRequestStatus.WITHDRAWN
            case FallbackRetentionRequestStatus.APPROVED:
                return next_ == FallbackRetentionRequestStatus.REJECTED
            case FallbackRetentionRequestStatus.REJECTED:
                return next_ == FallbackRetentionRequestStatus.WITHDRAWN
        return False

    def move_to(self, next_: FallbackRetentionRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback retention request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> FallbackRetentionRequest:
        return FallbackRetentionRequest(
            code=self.code,
            name=self.name,
            retries=self.retries,
            description=self.description,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_retention_request(code: str, name: str) -> FallbackRetentionRequest:
    """Starts a fallback retention request in status proposed."""
    return FallbackRetentionRequest(
        code=code,
        name=name,
        retries=0,
        description="",
        active=False,
        status=FallbackRetentionRequestStatus.PROPOSED,
    )


class FallbackRetentionRequestRule(Protocol):
    """A rule a fallback retention request must pass. Check returns its problems, or none."""

    def check(self, item: FallbackRetentionRequest) -> list[str]: ...


@dataclass
class FallbackRetentionRequestNameLengthRule:
    max_length: int

    def check(self, item: FallbackRetentionRequest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRetentionRequestActiveGuardRule:
    limit: int

    def check(self, item: FallbackRetentionRequest) -> list[str]:
        if item.active and item.retries > self.limit:
            return [f"retries {item.retries} exceeds {self.limit} while active"]
        return []


@dataclass
class FallbackRetentionRequestDescriptionLengthRule:
    max_length: int

    def check(self, item: FallbackRetentionRequest) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRetentionRequestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FallbackRetentionRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class FallbackRetentionRequestValidator:
    """Runs every rule of a fallback retention request."""

    rules: list[FallbackRetentionRequestRule]

    def validate(self, item: FallbackRetentionRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackRetentionRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackRetentionRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_retention_request_validator() -> FallbackRetentionRequestValidator:
    return FallbackRetentionRequestValidator(
        rules=[FallbackRetentionRequestNameLengthRule(max_length=1000), FallbackRetentionRequestActiveGuardRule(limit=80), FallbackRetentionRequestDescriptionLengthRule(max_length=1000), FallbackRetentionRequestAllowedCodeRule(allowed=["global", "global"])],
    )


class FallbackRetentionRequestStore(Protocol):
    """Keeps fallback retention requests by code."""

    def find(self, code: str) -> FallbackRetentionRequest | None: ...

    def save(self, item: FallbackRetentionRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackRetentionRequest]: ...


@dataclass
class MemoryFallbackRetentionRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackRetentionRequest]
    order: list[str]

    def find(self, code: str) -> FallbackRetentionRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackRetentionRequest) -> None:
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

    def list(self) -> list[FallbackRetentionRequest]:
        out: list[FallbackRetentionRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_retention_request_store() -> FallbackRetentionRequestStore:
    return MemoryFallbackRetentionRequestStore(items={}, order=[])


@dataclass
class CachedFallbackRetentionRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackRetentionRequestStore
    entries: dict[str, FallbackRetentionRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackRetentionRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackRetentionRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackRetentionRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackRetentionRequest]:
        return self.inner.list()


def new_cached_fallback_retention_request_store(
    inner: MemoryFallbackRetentionRequestStore,
    ttl: int,
    clock: Clock,
) -> FallbackRetentionRequestStore:
    return CachedFallbackRetentionRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackRetentionRequestQuery:
    """Selects fallback retention requests. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackRetentionRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackRetentionRequest]) -> list[FallbackRetentionRequest]:
        matched: list[FallbackRetentionRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_retention_requests(
    store: FallbackRetentionRequestStore,
    query: FallbackRetentionRequestQuery,
) -> list[FallbackRetentionRequest]:
    return query.apply(store.list())


class FallbackRetentionRequestStep(Protocol):
    """One step of the fallback retention request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackRetentionRequest, value: float) -> float: ...


@dataclass
class FlaggedFallbackRetentionRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackRetentionRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameFallbackRetentionRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: FallbackRetentionRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingFallbackRetentionRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackRetentionRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapFallbackRetentionRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackRetentionRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentFallbackRetentionRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackRetentionRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackRetentionRequestEngine:
    """Runs the fallback retention request steps in order and keeps a trace of each."""

    steps: list[FallbackRetentionRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackRetentionRequest) -> float:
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

    def evaluate_all(self, items: list[FallbackRetentionRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_retention_request_engine(flags: Registry) -> FallbackRetentionRequestEngine:
    return FallbackRetentionRequestEngine(
        steps=[FlaggedFallbackRetentionRequestAdjuster(flags=flags, flag="fallback-retention-request-manual", percent=3.6), NameFallbackRetentionRequestAdjuster(factors={"online": 0.84}), RoundingFallbackRetentionRequestAdjuster(step=0.1), CapFallbackRetentionRequestAdjuster(cap=16019.0), PercentFallbackRetentionRequestAdjuster(percent=-24.7)],
        trace=[],
        floor=0.8,
        ceiling=23225.4,
    )


@dataclass
class FallbackRetentionRequestView:
    """How screens and exports show a fallback retention request."""

    code_text: str
    name: str
    retries: str
    description: str
    active_text: str
    status_label: str


def to_fallback_retention_request_view(item: FallbackRetentionRequest) -> FallbackRetentionRequestView:
    return FallbackRetentionRequestView(
        code_text=item.code,
        name=truncate(item.name, 80),
        retries=str(item.retries),
        description=item.description,
        active_text=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_fallback_retention_request_views(
    items: list[FallbackRetentionRequest],
) -> list[FallbackRetentionRequestView]:
    views: list[FallbackRetentionRequestView] = []
    for item in items:
        views.append(to_fallback_retention_request_view(item))
    return views


def sum_fallback_retention_request_view(view: FallbackRetentionRequestView) -> float:
    parsed_retries = int(view.retries)
    return float(parsed_retries)


@dataclass
class FallbackRetentionRequestReport:
    """Totals of fallback retention requests by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_fallback_retention_request_report(
    title: str,
    items: list[FallbackRetentionRequest],
    clock: Clock,
) -> FallbackRetentionRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return FallbackRetentionRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackRetentionRequestWorkflow:
    """Moves fallback retention requests through their life cycle and keeps a journal of what it did."""

    store: FallbackRetentionRequestStore
    validator: FallbackRetentionRequestValidator
    clock: Clock
    journal: list[str]
    engine: FallbackRetentionRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback retention request {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackRetentionRequestStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback retention request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackRetentionRequestStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback retention request {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_fallback_retention_request_workflow(
    store: FallbackRetentionRequestStore,
    clock: Clock,
    flags: Registry,
) -> FallbackRetentionRequestWorkflow:
    return FallbackRetentionRequestWorkflow(
        store=store,
        validator=default_fallback_retention_request_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_retention_request_engine(flags),
    )


def fallback_retention_request_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_fallback_retention_request(score: float) -> str:
    """Names the band a fallback retention request score falls in."""
    if score < 31.7:
        return "ok"
    if score < 59.0:
        return "critical"
    if score < 68.2:
        return "elevated"
    if score < 89.6:
        return "watch"
    return "minimal"
