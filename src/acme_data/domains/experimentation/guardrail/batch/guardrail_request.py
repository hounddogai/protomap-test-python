"""Guardrail requests: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GuardrailRequestStatus(StrEnum):
    """Where a guardrail request is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GuardrailRequest:
    """The record of a guardrail request and its current status."""

    code: str
    name: str
    accuracy: float
    country: str
    duration_minutes: int
    version: int
    timezone: str
    status: GuardrailRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailRequestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GuardrailRequestStatus) -> bool:
        match self.status:
            case GuardrailRequestStatus.IDLE:
                return next_ == GuardrailRequestStatus.READY
            case GuardrailRequestStatus.WARMING:
                match next_:
                    case GuardrailRequestStatus.READY:
                        return True
                return False
            case GuardrailRequestStatus.READY:
                return next_ == GuardrailRequestStatus.STOPPED
            case GuardrailRequestStatus.DRAINING:
                match next_:
                    case GuardrailRequestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: GuardrailRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'guardrail request'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.duration_minutes) + self.accuracy, 2)

    def copy(self) -> GuardrailRequest:
        return GuardrailRequest(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            country=self.country,
            duration_minutes=self.duration_minutes,
            version=self.version,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_guardrail_request(code: str, name: str) -> GuardrailRequest:
    """Starts a guardrail request in status idle."""
    return GuardrailRequest(
        code=code,
        name=name,
        accuracy=0.0,
        country="",
        duration_minutes=0,
        version=0,
        timezone="",
        status=GuardrailRequestStatus.IDLE,
    )


class GuardrailRequestRule(Protocol):
    """A rule a guardrail request must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailRequest) -> list[str]: ...


@dataclass
class GuardrailRequestDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailRequest) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class GuardrailRequestVersionRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailRequest) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class GuardrailRequestCodePrefixRule:
    prefix: str

    def check(self, item: GuardrailRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GuardrailRequestCodeLengthRule:
    max_length: int

    def check(self, item: GuardrailRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailRequestValidator:
    """Runs every rule of a guardrail request."""

    rules: list[GuardrailRequestRule]

    def validate(self, item: GuardrailRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_request_validator() -> GuardrailRequestValidator:
    return GuardrailRequestValidator(
        rules=[GuardrailRequestDurationMinutesRangeRule(min=32, max=86400), GuardrailRequestVersionRangeRule(min=80, max=120), GuardrailRequestCodePrefixRule(prefix="X"), GuardrailRequestCodeLengthRule(max_length=255)],
    )


class GuardrailRequestStore(Protocol):
    """Keeps guardrail requests by code."""

    def find(self, code: str) -> GuardrailRequest | None: ...

    def save(self, item: GuardrailRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailRequest]: ...


@dataclass
class MemoryGuardrailRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailRequest]
    order: list[str]

    def find(self, code: str) -> GuardrailRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailRequest) -> None:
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

    def list(self) -> list[GuardrailRequest]:
        out: list[GuardrailRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_request_store() -> GuardrailRequestStore:
    return MemoryGuardrailRequestStore(items={}, order=[])


@dataclass
class CachedGuardrailRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailRequestStore
    entries: dict[str, GuardrailRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailRequest]:
        return self.inner.list()


def new_cached_guardrail_request_store(
    inner: MemoryGuardrailRequestStore,
    ttl: int,
    clock: Clock,
) -> GuardrailRequestStore:
    return CachedGuardrailRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailRequestQuery:
    """Selects guardrail requests. Empty fields match all."""

    country: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailRequest) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailRequest]) -> list[GuardrailRequest]:
        matched: list[GuardrailRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_requests(store: GuardrailRequestStore, query: GuardrailRequestQuery) -> list[GuardrailRequest]:
    return query.apply(store.list())


class GuardrailRequestModifier(Protocol):
    """One step of the guardrail request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailRequest, value: float) -> float: ...


@dataclass
class CountryGuardrailRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: GuardrailRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GuardrailRequestDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: GuardrailRequest, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class RoundingGuardrailRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GuardrailRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumGuardrailRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GuardrailRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GuardrailRequestEngine:
    """Runs the guardrail request steps in order and keeps a trace of each."""

    steps: list[GuardrailRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GuardrailRequest) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GuardrailRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_guardrail_request_engine() -> GuardrailRequestEngine:
    return GuardrailRequestEngine(
        steps=[CountryGuardrailRequestAdjuster(factors={"south": 0.73}), GuardrailRequestDurationMinutesOffsetAdjuster(weight=0.52), RoundingGuardrailRequestAdjuster(step=1.0), MinimumGuardrailRequestAdjuster(minimum=46.6)],
        trace=[],
        floor=1.5,
        ceiling=9957.6,
    )


@dataclass
class GuardrailRequestView:
    """How screens and exports show a guardrail request."""

    code: str
    name: str
    accuracy: str
    country: str
    duration_minutes_text: str
    version_text: str
    timezone: str
    status_label: str


def to_guardrail_request_view(item: GuardrailRequest) -> GuardrailRequestView:
    return GuardrailRequestView(
        code=item.code,
        name=truncate(item.name, 80),
        accuracy=format(item.accuracy, ".2f"),
        country=item.country,
        duration_minutes_text=str(item.duration_minutes),
        version_text=str(item.version),
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_request_views(items: list[GuardrailRequest]) -> list[GuardrailRequestView]:
    views: list[GuardrailRequestView] = []
    for item in items:
        views.append(to_guardrail_request_view(item))
    return views


def sum_guardrail_request_view(view: GuardrailRequestView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_version = int(view.version_text)
    return parsed_accuracy + float(parsed_duration_minutes) + float(parsed_version)


@dataclass
class GuardrailRequestReport:
    """Totals of guardrail requests by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_guardrail_request_report(
    title: str,
    items: list[GuardrailRequest],
    clock: Clock,
) -> GuardrailRequestReport:
    groups: dict[str, list[GuardrailRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GuardrailRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return GuardrailRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GuardrailRequestCoordinator:
    """Moves guardrail requests through their life cycle and keeps a journal of what it did."""

    store: GuardrailRequestStore
    validator: GuardrailRequestValidator
    clock: Clock
    journal: list[str]
    engine: GuardrailRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail request {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailRequestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailRequestStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail request {code} not found")
        result = self.engine.evaluate(item)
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


def new_guardrail_request_coordinator(store: GuardrailRequestStore, clock: Clock) -> GuardrailRequestCoordinator:
    return GuardrailRequestCoordinator(
        store=store,
        validator=default_guardrail_request_validator(),
        clock=clock,
        journal=[],
        engine=default_guardrail_request_engine(),
    )


def guardrail_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def guardrail_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_guardrail_request_code(code: str) -> str:
    """Puts a guardrail request code in its canonical GR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GR-"):
        return clean
    return f"GR-{clean.replace(' ', '-')}"


def classify_guardrail_request(score: float) -> str:
    """Names the band a guardrail request score falls in."""
    if score < 67.3:
        return "low"
    if score < 78.6:
        return "watch"
    return "ok"
