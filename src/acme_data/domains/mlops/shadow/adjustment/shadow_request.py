"""Shadow requests: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ShadowRequestStatus(StrEnum):
    """Where a shadow request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ShadowRequest:
    """The record of a shadow request and its current status."""

    code: str
    name: str
    created_at: int
    checksum: str
    batch_size: int
    ceiling: float
    segment: str
    watermark: int
    notes: str
    retries: int
    attributes: dict[str, str]
    status: ShadowRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ShadowRequestStatus) -> bool:
        match self.status:
            case ShadowRequestStatus.OPEN:
                return next_ == ShadowRequestStatus.REOPENED
            case ShadowRequestStatus.IN_REVIEW:
                match next_:
                    case ShadowRequestStatus.RESOLVED | ShadowRequestStatus.ARCHIVED:
                        return True
                return False
            case ShadowRequestStatus.RESOLVED:
                match next_:
                    case ShadowRequestStatus.ARCHIVED:
                        return True
                return False
            case ShadowRequestStatus.REOPENED:
                match next_:
                    case ShadowRequestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ShadowRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'shadow request'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(self.ceiling + float(self.retries), 2)

    def copy(self) -> ShadowRequest:
        return ShadowRequest(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            checksum=self.checksum,
            batch_size=self.batch_size,
            ceiling=self.ceiling,
            segment=self.segment,
            watermark=self.watermark,
            notes=self.notes,
            retries=self.retries,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_shadow_request(code: str, name: str) -> ShadowRequest:
    """Starts a shadow request in status open."""
    return ShadowRequest(
        code=code,
        name=name,
        created_at=0,
        checksum="",
        batch_size=0,
        ceiling=0.0,
        segment="",
        watermark=0,
        notes="",
        retries=0,
        attributes={},
        status=ShadowRequestStatus.OPEN,
    )


class ShadowRequestRule(Protocol):
    """A rule a shadow request must pass. Check returns its problems, or none."""

    def check(self, item: ShadowRequest) -> list[str]: ...


@dataclass
class ShadowRequestBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ShadowRequest) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowRequestWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ShadowRequest) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class ShadowRequestCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ShadowRequest) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class ShadowRequestValidator:
    """Runs every rule of a shadow request."""

    rules: list[ShadowRequestRule]

    def validate(self, item: ShadowRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ShadowRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_request_validator() -> ShadowRequestValidator:
    return ShadowRequestValidator(
        rules=[ShadowRequestBatchSizeRangeRule(min=120, max=120), ShadowRequestWatermarkRangeRule(min=64, max=86400), ShadowRequestCeilingRangeRule(min=3.3, max=4433.9)],
    )


class ShadowRequestStore(Protocol):
    """Keeps shadow requests by code."""

    def find(self, code: str) -> ShadowRequest | None: ...

    def save(self, item: ShadowRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowRequest]: ...


@dataclass
class MemoryShadowRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowRequest]
    order: list[str]

    def find(self, code: str) -> ShadowRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowRequest) -> None:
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

    def list(self) -> list[ShadowRequest]:
        out: list[ShadowRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_request_store() -> ShadowRequestStore:
    return MemoryShadowRequestStore(items={}, order=[])


@dataclass
class CachedShadowRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowRequestStore
    entries: dict[str, ShadowRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowRequest]:
        return self.inner.list()


def new_cached_shadow_request_store(inner: MemoryShadowRequestStore, ttl: int, clock: Clock) -> ShadowRequestStore:
    return CachedShadowRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowRequestQuery:
    """Selects shadow requests. Empty fields match all."""

    segment: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowRequest) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowRequest]) -> list[ShadowRequest]:
        matched: list[ShadowRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_requests(store: ShadowRequestStore, query: ShadowRequestQuery) -> list[ShadowRequest]:
    return query.apply(store.list())


class ShadowRequestModifier(Protocol):
    """One step of the shadow request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowRequest, value: float) -> float: ...


@dataclass
class FlaggedShadowRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ShadowRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapShadowRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ShadowRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentShadowRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ShadowRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredShadowRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ShadowRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ShadowRequestEngine:
    """Runs the shadow request steps in order and keeps a trace of each."""

    steps: list[ShadowRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ShadowRequest) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[ShadowRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_shadow_request_engine(flags: Registry) -> ShadowRequestEngine:
    return ShadowRequestEngine(
        steps=[FlaggedShadowRequestAdjuster(flags=flags, flag="shadow-request-batched", percent=2.8), CapShadowRequestAdjuster(cap=43097.0), PercentShadowRequestAdjuster(percent=9.7), TieredShadowRequestAdjuster(bounds=[2443.0, 2826.0, 7908.0, 8446.0], rates=[0.9, 0.98, 1.07, 1.01])],
        trace=[],
        floor=0.8,
        ceiling=37051.1,
    )


@dataclass
class ShadowRequestView:
    """How screens and exports show a shadow request."""

    code: str
    name: str
    created_at: str
    checksum: str
    batch_size_text: str
    ceiling: str
    segment: str
    watermark: str
    notes: str
    retries: str
    status_label: str


def to_shadow_request_view(item: ShadowRequest) -> ShadowRequestView:
    return ShadowRequestView(
        code=truncate(item.code, 120),
        name=truncate(item.name, 40),
        created_at=str(item.created_at),
        checksum=item.checksum,
        batch_size_text=str(item.batch_size),
        ceiling=format(item.ceiling, ".2f"),
        segment=item.segment,
        watermark=str(item.watermark),
        notes=item.notes,
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_shadow_request_views(items: list[ShadowRequest]) -> list[ShadowRequestView]:
    views: list[ShadowRequestView] = []
    for item in items:
        views.append(to_shadow_request_view(item))
    return views


def sum_shadow_request_view(view: ShadowRequestView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_batch_size = int(view.batch_size_text)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_created_at) + float(parsed_batch_size) + parsed_ceiling


@dataclass
class ShadowRequestReport:
    """Totals of shadow requests by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_shadow_request_report(title: str, items: list[ShadowRequest], clock: Clock) -> ShadowRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return ShadowRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ShadowRequestService:
    """Moves shadow requests through their life cycle and keeps a journal of what it did."""

    store: ShadowRequestStore
    validator: ShadowRequestValidator
    clock: Clock
    journal: list[str]
    engine: ShadowRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow request {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowRequestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowRequestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow request {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_shadow_request_service(store: ShadowRequestStore, clock: Clock, flags: Registry) -> ShadowRequestService:
    return ShadowRequestService(
        store=store,
        validator=default_shadow_request_validator(),
        clock=clock,
        journal=[],
        engine=default_shadow_request_engine(flags),
    )


def merge_shadow_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def shadow_request_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_shadow_request_code(code: str) -> str:
    """Puts a shadow request code in its canonical SR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SR-"):
        return clean
    return f"SR-{clean.replace(' ', '-')}"
