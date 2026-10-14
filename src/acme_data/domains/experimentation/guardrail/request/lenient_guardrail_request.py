"""Lenient guardrail requests: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientGuardrailRequestStatus(StrEnum):
    """Where a lenient guardrail request is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientGuardrailRequest:
    """One lenient guardrail request, with what the planners need to act on it."""

    code: str
    name: str
    channel: str
    tags: list[str]
    score: float
    contact_email: str
    summary: str
    revision: int
    capacity: int
    unit: str
    status: LenientGuardrailRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientGuardrailRequestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientGuardrailRequestStatus) -> bool:
        match self.status:
            case LenientGuardrailRequestStatus.NEW:
                return next_ == LenientGuardrailRequestStatus.DONE or next_ == LenientGuardrailRequestStatus.FAILED
            case LenientGuardrailRequestStatus.QUEUED:
                match next_:
                    case LenientGuardrailRequestStatus.RUNNING:
                        return True
                return False
            case LenientGuardrailRequestStatus.RUNNING:
                return next_ == LenientGuardrailRequestStatus.FAILED
            case LenientGuardrailRequestStatus.DONE:
                match next_:
                    case LenientGuardrailRequestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientGuardrailRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient guardrail request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_total(self) -> float:
        return round(float(self.capacity) + float(self.revision), 2)

    def copy(self) -> LenientGuardrailRequest:
        return LenientGuardrailRequest(
            code=self.code,
            name=self.name,
            channel=self.channel,
            tags=self.tags,
            score=self.score,
            contact_email=self.contact_email,
            summary=self.summary,
            revision=self.revision,
            capacity=self.capacity,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_lenient_guardrail_request(code: str, name: str) -> LenientGuardrailRequest:
    """Starts a lenient guardrail request in status new."""
    return LenientGuardrailRequest(
        code=code,
        name=name,
        channel="",
        tags=[],
        score=0.0,
        contact_email="",
        summary="",
        revision=0,
        capacity=0,
        unit="",
        status=LenientGuardrailRequestStatus.NEW,
    )


class LenientGuardrailRequestRule(Protocol):
    """A rule a lenient guardrail request must pass. Check returns its problems, or none."""

    def check(self, item: LenientGuardrailRequest) -> list[str]: ...


@dataclass
class LenientGuardrailRequestCodePrefixRule:
    prefix: str

    def check(self, item: LenientGuardrailRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientGuardrailRequestRequiredCodeRule:
    message: str

    def check(self, item: LenientGuardrailRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientGuardrailRequestChannelLengthRule:
    max_length: int

    def check(self, item: LenientGuardrailRequest) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientGuardrailRequestContactEmailLengthRule:
    max_length: int

    def check(self, item: LenientGuardrailRequest) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientGuardrailRequestAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: LenientGuardrailRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is expired"]
        return []


@dataclass
class LenientGuardrailRequestRequiredNameRule:
    message: str

    def check(self, item: LenientGuardrailRequest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientGuardrailRequestValidator:
    """Runs every rule of a lenient guardrail request."""

    rules: list[LenientGuardrailRequestRule]

    def validate(self, item: LenientGuardrailRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientGuardrailRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientGuardrailRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_guardrail_request_validator() -> LenientGuardrailRequestValidator:
    return LenientGuardrailRequestValidator(
        rules=[LenientGuardrailRequestCodePrefixRule(prefix="ACM"), LenientGuardrailRequestRequiredCodeRule(message="lenient guardrail request needs a value"), LenientGuardrailRequestChannelLengthRule(max_length=86400), LenientGuardrailRequestContactEmailLengthRule(max_length=16), LenientGuardrailRequestAllowedSummaryRule(allowed=[]), LenientGuardrailRequestRequiredNameRule(message="lenient guardrail request needs a value")],
    )


class LenientGuardrailRequestStore(Protocol):
    """Keeps lenient guardrail requests by code."""

    def find(self, code: str) -> LenientGuardrailRequest | None: ...

    def save(self, item: LenientGuardrailRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientGuardrailRequest]: ...


@dataclass
class MemoryLenientGuardrailRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientGuardrailRequest]
    order: list[str]

    def find(self, code: str) -> LenientGuardrailRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientGuardrailRequest) -> None:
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

    def list(self) -> list[LenientGuardrailRequest]:
        out: list[LenientGuardrailRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_guardrail_request_store() -> LenientGuardrailRequestStore:
    return MemoryLenientGuardrailRequestStore(items={}, order=[])


@dataclass
class CachedLenientGuardrailRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientGuardrailRequestStore
    entries: dict[str, LenientGuardrailRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientGuardrailRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientGuardrailRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientGuardrailRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientGuardrailRequest]:
        return self.inner.list()


def new_cached_lenient_guardrail_request_store(
    inner: MemoryLenientGuardrailRequestStore,
    ttl: int,
    clock: Clock,
) -> LenientGuardrailRequestStore:
    return CachedLenientGuardrailRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientGuardrailRequestQuery:
    """Selects lenient guardrail requests. Empty fields match all."""

    channel: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientGuardrailRequest) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientGuardrailRequest]) -> list[LenientGuardrailRequest]:
        matched: list[LenientGuardrailRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_guardrail_requests(
    store: LenientGuardrailRequestStore,
    query: LenientGuardrailRequestQuery,
) -> list[LenientGuardrailRequest]:
    return query.apply(store.list())


class LenientGuardrailRequestModifier(Protocol):
    """One step of the lenient guardrail request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientGuardrailRequest, value: float) -> float: ...


@dataclass
class PercentLenientGuardrailRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientGuardrailRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLenientGuardrailRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientGuardrailRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientGuardrailRequestRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: LenientGuardrailRequest, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class ChannelLenientGuardrailRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: LenientGuardrailRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLenientGuardrailRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientGuardrailRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientGuardrailRequestEngine:
    """Runs the lenient guardrail request steps in order and keeps a trace of each."""

    steps: list[LenientGuardrailRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientGuardrailRequest) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientGuardrailRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_guardrail_request_engine() -> LenientGuardrailRequestEngine:
    return LenientGuardrailRequestEngine(
        steps=[PercentLenientGuardrailRequestAdjuster(percent=-13.5), MinimumLenientGuardrailRequestAdjuster(minimum=47.8), LenientGuardrailRequestRevisionOffsetAdjuster(weight=0.62), ChannelLenientGuardrailRequestAdjuster(factors={"east": 0.97, "central": 0.89, "online": 0.87}), RoundingLenientGuardrailRequestAdjuster(step=0.05)],
        trace=[],
        floor=0.1,
        ceiling=4785.6,
    )


@dataclass
class LenientGuardrailRequestReport:
    """Totals of lenient guardrail requests by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_lenient_guardrail_request_report(
    title: str,
    items: list[LenientGuardrailRequest],
    clock: Clock,
) -> LenientGuardrailRequestReport:
    groups: dict[str, list[LenientGuardrailRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientGuardrailRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return LenientGuardrailRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientGuardrailRequestService:
    """Moves lenient guardrail requests through their life cycle and keeps a journal of what it did."""

    store: LenientGuardrailRequestStore
    validator: LenientGuardrailRequestValidator
    clock: Clock
    journal: list[str]
    engine: LenientGuardrailRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient guardrail request {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientGuardrailRequestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient guardrail request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientGuardrailRequestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient guardrail request {code} not found")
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


def new_lenient_guardrail_request_service(
    store: LenientGuardrailRequestStore,
    clock: Clock,
) -> LenientGuardrailRequestService:
    return LenientGuardrailRequestService(
        store=store,
        validator=default_lenient_guardrail_request_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_guardrail_request_engine(),
    )


def lenient_guardrail_request_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def lenient_guardrail_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17220.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17220.0:
            break
        spent += amount
        accepted += 1
    return accepted
