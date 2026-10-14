"""Purpose requests: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.mapping.masking_rule_mapping import (
    normalize_masking_rule_mapping_code,
)
from acme_data.domains.governance.masking_rule.mapping.masking_rule_request import MaskingRuleRequest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class PurposeRequestStatus(StrEnum):
    """Where a purpose request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PurposeRequest:
    """A purpose request as the purpose team keeps it."""

    code: str
    name: str
    duration_minutes: int
    phone: str
    ceiling: float
    threshold: float
    locale: str
    limit: int
    status: PurposeRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PurposeRequestStatus) -> bool:
        match self.status:
            case PurposeRequestStatus.PLANNED:
                return next_ == PurposeRequestStatus.CANCELLED
            case PurposeRequestStatus.SCHEDULED:
                match next_:
                    case PurposeRequestStatus.IN_PROGRESS | PurposeRequestStatus.CANCELLED:
                        return True
                return False
            case PurposeRequestStatus.IN_PROGRESS:
                return next_ == PurposeRequestStatus.COMPLETED or next_ == PurposeRequestStatus.CANCELLED
            case PurposeRequestStatus.COMPLETED:
                match next_:
                    case PurposeRequestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_volume(self) -> float:
        return round(self.ceiling - float(self.limit), 2)

    def copy(self) -> PurposeRequest:
        return PurposeRequest(
            code=self.code,
            name=self.name,
            duration_minutes=self.duration_minutes,
            phone=self.phone,
            ceiling=self.ceiling,
            threshold=self.threshold,
            locale=self.locale,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_purpose_request(code: str, name: str) -> PurposeRequest:
    """Starts a purpose request in status planned."""
    return PurposeRequest(
        code=code,
        name=name,
        duration_minutes=0,
        phone="",
        ceiling=0.0,
        threshold=0.0,
        locale="",
        limit=0,
        status=PurposeRequestStatus.PLANNED,
    )


class PurposeRequestRule(Protocol):
    """A rule a purpose request must pass. Check returns its problems, or none."""

    def check(self, item: PurposeRequest) -> list[str]: ...


@dataclass
class PurposeRequestRequiredLocaleRule:
    message: str

    def check(self, item: PurposeRequest) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeRequestPhoneLengthRule:
    max_length: int

    def check(self, item: PurposeRequest) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeRequestRequiredPhoneRule:
    message: str

    def check(self, item: PurposeRequest) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeRequestCeilingRangeRule:
    min: float
    max: float

    def check(self, item: PurposeRequest) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class PurposeRequestLimitRangeRule:
    min: int
    max: int

    def check(self, item: PurposeRequest) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class PurposeRequestValidator:
    """Runs every rule of a purpose request."""

    rules: list[PurposeRequestRule]

    def validate(self, item: PurposeRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PurposeRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_request_validator() -> PurposeRequestValidator:
    return PurposeRequestValidator(
        rules=[PurposeRequestRequiredLocaleRule(message="purpose request needs an entry"), PurposeRequestPhoneLengthRule(max_length=255), PurposeRequestRequiredPhoneRule(message="purpose request needs an entry"), PurposeRequestCeilingRangeRule(min=1.0, max=108.8), PurposeRequestLimitRangeRule(min=32, max=255)],
    )


class PurposeRequestStore(Protocol):
    """Keeps purpose requests by code."""

    def find(self, code: str) -> PurposeRequest | None: ...

    def save(self, item: PurposeRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeRequest]: ...


@dataclass
class MemoryPurposeRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeRequest]
    order: list[str]

    def find(self, code: str) -> PurposeRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeRequest) -> None:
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

    def list(self) -> list[PurposeRequest]:
        out: list[PurposeRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_request_store() -> PurposeRequestStore:
    return MemoryPurposeRequestStore(items={}, order=[])


@dataclass
class CachedPurposeRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeRequestStore
    entries: dict[str, PurposeRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeRequest]:
        return self.inner.list()


def new_cached_purpose_request_store(
    inner: MemoryPurposeRequestStore,
    ttl: int,
    clock: Clock,
) -> PurposeRequestStore:
    return CachedPurposeRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeRequestQuery:
    """Selects purpose requests. Empty fields match all."""

    locale: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeRequest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeRequest]) -> list[PurposeRequest]:
        matched: list[PurposeRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_requests(store: PurposeRequestStore, query: PurposeRequestQuery) -> list[PurposeRequest]:
    return query.apply(store.list())


class PurposeRequestFactor(Protocol):
    """One step of the purpose request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeRequest, value: float) -> float: ...


@dataclass
class FlaggedPurposeRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PurposeRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentPurposeRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PurposeRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocalePurposeRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: PurposeRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PurposeRequestEngine:
    """Runs the purpose request steps in order and keeps a trace of each."""

    steps: list[PurposeRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PurposeRequest) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PurposeRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_purpose_request_engine(flags: Registry) -> PurposeRequestEngine:
    return PurposeRequestEngine(
        steps=[FlaggedPurposeRequestAdjuster(flags=flags, flag="purpose-request-manual", percent=-9.9), PercentPurposeRequestAdjuster(percent=7.6), LocalePurposeRequestAdjuster(factors={"online": 1.11, "south": 1.06})],
        trace=[],
        floor=3.2,
        ceiling=70953.8,
    )


@dataclass
class PurposeRequestView:
    """How screens and exports show a purpose request."""

    code: str
    name_text: str
    duration_minutes_text: str
    phone: str
    ceiling_text: str
    threshold: str
    locale: str
    limit: str
    status_label: str


def to_purpose_request_view(item: PurposeRequest) -> PurposeRequestView:
    return PurposeRequestView(
        code=item.code,
        name_text=item.name,
        duration_minutes_text=str(item.duration_minutes),
        phone=truncate(item.phone, 120),
        ceiling_text=format(item.ceiling, ".2f"),
        threshold=format(item.threshold, ".2f"),
        locale=truncate(item.locale, 40),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_request_views(items: list[PurposeRequest]) -> list[PurposeRequestView]:
    views: list[PurposeRequestView] = []
    for item in items:
        views.append(to_purpose_request_view(item))
    return views


def sum_purpose_request_view(view: PurposeRequestView) -> float:
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_ceiling = float(view.ceiling_text)
    parsed_threshold = float(view.threshold)
    return float(parsed_duration_minutes) + parsed_ceiling + parsed_threshold


@dataclass
class PurposeRequestDesk:
    """Moves purpose requests through their life cycle and keeps a journal of what it did."""

    store: PurposeRequestStore
    validator: PurposeRequestValidator
    clock: Clock
    journal: list[str]
    engine: PurposeRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose request {code} not found")
        self.validator.require_valid(item)
        item.move_to(PurposeRequestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PurposeRequestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose request {code} not found")
        result = self.engine.run(item)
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


def new_purpose_request_desk(store: PurposeRequestStore, clock: Clock, flags: Registry) -> PurposeRequestDesk:
    return PurposeRequestDesk(
        store=store,
        validator=default_purpose_request_validator(),
        clock=clock,
        journal=[],
        engine=default_purpose_request_engine(flags),
    )


def purpose_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def purpose_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77663.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77663.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_masking_rule_requests_for_request(items: list[MaskingRuleRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_purpose_requests_from_request(items: list[MaskingRuleRequest]) -> list[PurposeRequest]:
    out: list[PurposeRequest] = []
    for item in items:
        derived = new_purpose_request(item.code + "-copy", item.label())
        out.append(derived)
    return out


def compute_purpose_request(item: PurposeRequest) -> str:
    return normalize_masking_rule_mapping_code(item.code)
