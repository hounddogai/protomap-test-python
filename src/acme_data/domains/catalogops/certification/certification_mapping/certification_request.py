"""Certification requests: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.draft.classification_record import classification_record_weight
from acme_data.domains.catalogops.classification.draft.tiered_classification_adjustment import (
    TieredClassificationAdjustment,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CertificationRequestStatus(StrEnum):
    """Where a certification request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CertificationRequest:
    """A certification request. Its code is unique within a tenant."""

    code: str
    label: str
    owner_id: str
    retries: int
    unit: str
    duration_minutes: int
    batch_size: int
    margin: float
    freshness_hours: int
    watermark: int
    status: CertificationRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CertificationRequestStatus) -> bool:
        match self.status:
            case CertificationRequestStatus.OPEN:
                match next_:
                    case CertificationRequestStatus.REOPENED:
                        return True
                return False
            case CertificationRequestStatus.IN_REVIEW:
                match next_:
                    case CertificationRequestStatus.REOPENED:
                        return True
                return False
            case CertificationRequestStatus.RESOLVED:
                match next_:
                    case CertificationRequestStatus.REOPENED | CertificationRequestStatus.ARCHIVED:
                        return True
                return False
            case CertificationRequestStatus.REOPENED:
                return next_ == CertificationRequestStatus.ARCHIVED
        return False

    def move_to(self, next_: CertificationRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_volume(self) -> float:
        return round(float(self.freshness_hours) + float(self.watermark), 2)

    def copy(self) -> CertificationRequest:
        return CertificationRequest(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            retries=self.retries,
            unit=self.unit,
            duration_minutes=self.duration_minutes,
            batch_size=self.batch_size,
            margin=self.margin,
            freshness_hours=self.freshness_hours,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_certification_request(code: str, label: str) -> CertificationRequest:
    """Starts a certification request in status open."""
    return CertificationRequest(
        code=code,
        label=label,
        owner_id="",
        retries=0,
        unit="",
        duration_minutes=0,
        batch_size=0,
        margin=0.0,
        freshness_hours=0,
        watermark=0,
        status=CertificationRequestStatus.OPEN,
    )


class CertificationRequestRule(Protocol):
    """A rule a certification request must pass. Check returns its problems, or none."""

    def check(self, item: CertificationRequest) -> list[str]: ...


@dataclass
class CertificationRequestMarginRangeRule:
    min: float
    max: float

    def check(self, item: CertificationRequest) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class CertificationRequestCodePrefixRule:
    prefix: str

    def check(self, item: CertificationRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CertificationRequestDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: CertificationRequest) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class CertificationRequestBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: CertificationRequest) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationRequestValidator:
    """Runs every rule of a certification request."""

    rules: list[CertificationRequestRule]

    def validate(self, item: CertificationRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CertificationRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_request_validator() -> CertificationRequestValidator:
    return CertificationRequestValidator(
        rules=[CertificationRequestMarginRangeRule(min=4.3, max=2899.8), CertificationRequestCodePrefixRule(prefix="ACM"), CertificationRequestDurationMinutesRangeRule(min=80, max=80), CertificationRequestBatchSizeRangeRule(min=255, max=1000)],
    )


class CertificationRequestStore(Protocol):
    """Keeps certification requests by code."""

    def find(self, code: str) -> CertificationRequest | None: ...

    def save(self, item: CertificationRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationRequest]: ...


@dataclass
class MemoryCertificationRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationRequest]
    order: list[str]

    def find(self, code: str) -> CertificationRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationRequest) -> None:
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

    def list(self) -> list[CertificationRequest]:
        out: list[CertificationRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_request_store() -> CertificationRequestStore:
    return MemoryCertificationRequestStore(items={}, order=[])


@dataclass
class CachedCertificationRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationRequestStore
    entries: dict[str, CertificationRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationRequest]:
        return self.inner.list()


def new_cached_certification_request_store(
    inner: MemoryCertificationRequestStore,
    ttl: int,
    clock: Clock,
) -> CertificationRequestStore:
    return CachedCertificationRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationRequestQuery:
    """Selects certification requests. Empty fields match all."""

    unit: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationRequest) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationRequest]) -> list[CertificationRequest]:
        matched: list[CertificationRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_requests(
    store: CertificationRequestStore,
    query: CertificationRequestQuery,
) -> list[CertificationRequest]:
    return query.apply(store.list())


class CertificationRequestAdjuster(Protocol):
    """One step of the certification request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationRequest, value: float) -> float: ...


@dataclass
class MinimumCertificationRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CertificationRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingCertificationRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CertificationRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentCertificationRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CertificationRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CertificationRequestEngine:
    """Runs the certification request steps in order and keeps a trace of each."""

    steps: list[CertificationRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CertificationRequest) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CertificationRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_certification_request_engine() -> CertificationRequestEngine:
    return CertificationRequestEngine(
        steps=[MinimumCertificationRequestAdjuster(minimum=4.4), RoundingCertificationRequestAdjuster(step=0.1), PercentCertificationRequestAdjuster(percent=14.5)],
        trace=[],
        floor=4.2,
        ceiling=49737.9,
    )


@dataclass
class CertificationRequestView:
    """How screens and exports show a certification request."""

    code: str
    label: str
    owner_id: str
    retries: str
    unit: str
    duration_minutes_text: str
    batch_size: str
    margin: str
    freshness_hours: str
    watermark_text: str
    status_label: str


def to_certification_request_view(item: CertificationRequest) -> CertificationRequestView:
    return CertificationRequestView(
        code=item.code,
        label=item.label,
        owner_id=item.owner_id,
        retries=str(item.retries),
        unit=truncate(item.unit, 80),
        duration_minutes_text=str(item.duration_minutes),
        batch_size=str(item.batch_size),
        margin=format(item.margin, ".2f"),
        freshness_hours=str(item.freshness_hours),
        watermark_text=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_certification_request_views(items: list[CertificationRequest]) -> list[CertificationRequestView]:
    views: list[CertificationRequestView] = []
    for item in items:
        views.append(to_certification_request_view(item))
    return views


def sum_certification_request_view(view: CertificationRequestView) -> float:
    parsed_retries = int(view.retries)
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_retries) + float(parsed_duration_minutes) + float(parsed_batch_size)


@dataclass
class CertificationRequestService:
    """Moves certification requests through their life cycle and keeps a journal of what it did."""

    store: CertificationRequestStore
    validator: CertificationRequestValidator
    clock: Clock
    journal: list[str]
    engine: CertificationRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification request {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationRequestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationRequestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification request {code} not found")
        result = self.engine.price(item)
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


def new_certification_request_service(
    store: CertificationRequestStore,
    clock: Clock,
) -> CertificationRequestService:
    return CertificationRequestService(
        store=store,
        validator=default_certification_request_validator(),
        clock=clock,
        journal=[],
        engine=default_certification_request_engine(),
    )


def normalize_certification_request_code(code: str) -> str:
    """Puts a certification request code in its canonical CR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CR-"):
        return clean
    return f"CR-{clean.replace(' ', '-')}"


def certification_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def probe_certification_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("certification-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def certification_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53045.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53045.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_tiered_classification_adjustments_for_request(
    items: list[TieredClassificationAdjustment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_certification_requests_from_adjustment(
    items: list[TieredClassificationAdjustment],
) -> list[CertificationRequest]:
    out: list[CertificationRequest] = []
    for item in items:
        derived = new_certification_request(item.code + "-plan", item.label())
        out.append(derived)
    return out


def normalize_certification_request(item: CertificationRequest) -> float:
    return classification_record_weight(7, True)
