"""Scheduled certification requests: the record, its validation rules, stores, calculation, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class ScheduledCertificationRequestStatus(StrEnum):
    """Where a scheduled certification request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledCertificationRequest:
    """One scheduled certification request, with what the planners need to act on it."""

    code: str
    title: str
    grace_days: int
    starts_at: int
    owner_id: str
    status: ScheduledCertificationRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCertificationRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCertificationRequestStatus) -> bool:
        match self.status:
            case ScheduledCertificationRequestStatus.OPEN:
                return next_ == ScheduledCertificationRequestStatus.RESOLVED or next_ == ScheduledCertificationRequestStatus.ARCHIVED
            case ScheduledCertificationRequestStatus.IN_REVIEW:
                match next_:
                    case ScheduledCertificationRequestStatus.RESOLVED | ScheduledCertificationRequestStatus.ARCHIVED:
                        return True
                return False
            case ScheduledCertificationRequestStatus.RESOLVED:
                return next_ == ScheduledCertificationRequestStatus.ARCHIVED
            case ScheduledCertificationRequestStatus.REOPENED:
                return next_ == ScheduledCertificationRequestStatus.ARCHIVED
        return False

    def move_to(self, next_: ScheduledCertificationRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled certification request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_total(self) -> float:
        return round(float(self.starts_at) * float(self.grace_days), 2)

    def copy(self) -> ScheduledCertificationRequest:
        return ScheduledCertificationRequest(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            starts_at=self.starts_at,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_certification_request(code: str, title: str) -> ScheduledCertificationRequest:
    """Starts a scheduled certification request in status open."""
    return ScheduledCertificationRequest(
        code=code,
        title=title,
        grace_days=0,
        starts_at=0,
        owner_id="",
        status=ScheduledCertificationRequestStatus.OPEN,
    )


class ScheduledCertificationRequestRule(Protocol):
    """A rule a scheduled certification request must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCertificationRequest) -> list[str]: ...


@dataclass
class ScheduledCertificationRequestRequiredTitleRule:
    message: str

    def check(self, item: ScheduledCertificationRequest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCertificationRequestTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledCertificationRequest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCertificationRequestCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledCertificationRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCertificationRequestRequiredCodeRule:
    message: str

    def check(self, item: ScheduledCertificationRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCertificationRequestValidator:
    """Runs every rule of a scheduled certification request."""

    rules: list[ScheduledCertificationRequestRule]

    def validate(self, item: ScheduledCertificationRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledCertificationRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCertificationRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_certification_request_validator() -> ScheduledCertificationRequestValidator:
    return ScheduledCertificationRequestValidator(
        rules=[ScheduledCertificationRequestRequiredTitleRule(message="scheduled certification request needs this field"), ScheduledCertificationRequestTitleLengthRule(max_length=255), ScheduledCertificationRequestCodeLengthRule(max_length=3600), ScheduledCertificationRequestRequiredCodeRule(message="scheduled certification request needs a value")],
    )


class ScheduledCertificationRequestStore(Protocol):
    """Keeps scheduled certification requests by code."""

    def find(self, code: str) -> ScheduledCertificationRequest | None: ...

    def save(self, item: ScheduledCertificationRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCertificationRequest]: ...


@dataclass
class MemoryScheduledCertificationRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCertificationRequest]
    order: list[str]

    def find(self, code: str) -> ScheduledCertificationRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCertificationRequest) -> None:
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

    def list(self) -> list[ScheduledCertificationRequest]:
        out: list[ScheduledCertificationRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_certification_request_store() -> ScheduledCertificationRequestStore:
    return MemoryScheduledCertificationRequestStore(items={}, order=[])


@dataclass
class CachedScheduledCertificationRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCertificationRequestStore
    entries: dict[str, ScheduledCertificationRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCertificationRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCertificationRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCertificationRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCertificationRequest]:
        return self.inner.list()


def new_cached_scheduled_certification_request_store(
    inner: MemoryScheduledCertificationRequestStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCertificationRequestStore:
    return CachedScheduledCertificationRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCertificationRequestQuery:
    """Selects scheduled certification requests. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCertificationRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCertificationRequest]) -> list[ScheduledCertificationRequest]:
        matched: list[ScheduledCertificationRequest] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_certification_requests(
    store: ScheduledCertificationRequestStore,
    query: ScheduledCertificationRequestQuery,
) -> list[ScheduledCertificationRequest]:
    return query.apply(store.list())


class ScheduledCertificationRequestModifier(Protocol):
    """One step of the scheduled certification request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledCertificationRequest, value: float) -> float: ...


@dataclass
class PercentScheduledCertificationRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledCertificationRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapScheduledCertificationRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledCertificationRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleScheduledCertificationRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ScheduledCertificationRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedScheduledCertificationRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledCertificationRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledCertificationRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledCertificationRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledCertificationRequestStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: ScheduledCertificationRequest, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class ScheduledCertificationRequestEngine:
    """Runs the scheduled certification request steps in order and keeps a trace of each."""

    steps: list[ScheduledCertificationRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledCertificationRequest) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledCertificationRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_certification_request_engine(flags: Registry) -> ScheduledCertificationRequestEngine:
    return ScheduledCertificationRequestEngine(
        steps=[PercentScheduledCertificationRequestAdjuster(percent=-17.1), CapScheduledCertificationRequestAdjuster(cap=10508.0), TitleScheduledCertificationRequestAdjuster(factors={"north": 1.05, "online": 1.18, "south": 1.28}), FlaggedScheduledCertificationRequestAdjuster(flags=flags, flag="scheduled-certification-request-seasonal", percent=-8.7), RoundingScheduledCertificationRequestAdjuster(step=5.0), ScheduledCertificationRequestStartsAtOffsetAdjuster(weight=0.37)],
        trace=[],
        floor=0.7,
        ceiling=27217.4,
    )


@dataclass
class ScheduledCertificationRequestDesk:
    """Moves scheduled certification requests through their life cycle and keeps a journal of what it did."""

    store: ScheduledCertificationRequestStore
    validator: ScheduledCertificationRequestValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledCertificationRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled certification request {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledCertificationRequestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled certification request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledCertificationRequestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled certification request {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_certification_request_desk(
    store: ScheduledCertificationRequestStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledCertificationRequestDesk:
    return ScheduledCertificationRequestDesk(
        store=store,
        validator=default_scheduled_certification_request_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_certification_request_engine(flags),
    )


def scheduled_certification_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53338.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53338.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_scheduled_certification_request_code(code: str) -> str:
    """Puts a scheduled certification request code in its canonical SCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCR-"):
        return clean
    return f"SCR-{clean.replace(' ', '-')}"


def scheduled_certification_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
