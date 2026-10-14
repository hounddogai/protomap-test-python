"""Manual warehouse credit requests: the record, its validation rules, stores, calculation, views, reports, workflow,
and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualWarehouseCreditRequestStatus(StrEnum):
    """Where a manual warehouse credit request is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ManualWarehouseCreditRequest:
    """One manual warehouse credit request, with what the planners need to act on it."""

    code: str
    name: str
    starts_at: int
    phone: str
    feature_name: str
    sample_rate: float
    bytes_scanned: int
    version: int
    rate: float
    watermark: int
    status: ManualWarehouseCreditRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualWarehouseCreditRequestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ManualWarehouseCreditRequestStatus) -> bool:
        match self.status:
            case ManualWarehouseCreditRequestStatus.CREATED:
                match next_:
                    case ManualWarehouseCreditRequestStatus.VALIDATED | ManualWarehouseCreditRequestStatus.PUBLISHED:
                        return True
                return False
            case ManualWarehouseCreditRequestStatus.VALIDATED:
                return next_ == ManualWarehouseCreditRequestStatus.RETIRED
            case ManualWarehouseCreditRequestStatus.PUBLISHED:
                return next_ == ManualWarehouseCreditRequestStatus.RETIRED
        return False

    def move_to(self, next_: ManualWarehouseCreditRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual warehouse credit request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_total(self) -> float:
        return round(float(self.watermark) + float(self.bytes_scanned), 2)

    def copy(self) -> ManualWarehouseCreditRequest:
        return ManualWarehouseCreditRequest(
            code=self.code,
            name=self.name,
            starts_at=self.starts_at,
            phone=self.phone,
            feature_name=self.feature_name,
            sample_rate=self.sample_rate,
            bytes_scanned=self.bytes_scanned,
            version=self.version,
            rate=self.rate,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_warehouse_credit_request(code: str, name: str) -> ManualWarehouseCreditRequest:
    """Starts a manual warehouse credit request in status created."""
    return ManualWarehouseCreditRequest(
        code=code,
        name=name,
        starts_at=0,
        phone="",
        feature_name="",
        sample_rate=0.0,
        bytes_scanned=0,
        version=0,
        rate=0.0,
        watermark=0,
        status=ManualWarehouseCreditRequestStatus.CREATED,
    )


class ManualWarehouseCreditRequestRule(Protocol):
    """A rule a manual warehouse credit request must pass. Check returns its problems, or none."""

    def check(self, item: ManualWarehouseCreditRequest) -> list[str]: ...


@dataclass
class ManualWarehouseCreditRequestRequiredFeatureNameRule:
    message: str

    def check(self, item: ManualWarehouseCreditRequest) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualWarehouseCreditRequestSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ManualWarehouseCreditRequest) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualWarehouseCreditRequestCodePrefixRule:
    prefix: str

    def check(self, item: ManualWarehouseCreditRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualWarehouseCreditRequestRequiredNameRule:
    message: str

    def check(self, item: ManualWarehouseCreditRequest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualWarehouseCreditRequestVersionRangeRule:
    min: int
    max: int

    def check(self, item: ManualWarehouseCreditRequest) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class ManualWarehouseCreditRequestRequiredPhoneRule:
    message: str

    def check(self, item: ManualWarehouseCreditRequest) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualWarehouseCreditRequestValidator:
    """Runs every rule of a manual warehouse credit request."""

    rules: list[ManualWarehouseCreditRequestRule]

    def validate(self, item: ManualWarehouseCreditRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualWarehouseCreditRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualWarehouseCreditRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_warehouse_credit_request_validator() -> ManualWarehouseCreditRequestValidator:
    return ManualWarehouseCreditRequestValidator(
        rules=[ManualWarehouseCreditRequestRequiredFeatureNameRule(message="manual warehouse credit request needs an entry"), ManualWarehouseCreditRequestSampleRateRangeRule(min=3.3, max=444.7), ManualWarehouseCreditRequestCodePrefixRule(prefix="ACM"), ManualWarehouseCreditRequestRequiredNameRule(message="manual warehouse credit request needs an entry"), ManualWarehouseCreditRequestVersionRangeRule(min=64, max=3600), ManualWarehouseCreditRequestRequiredPhoneRule(message="manual warehouse credit request needs a value")],
    )


class ManualWarehouseCreditRequestStore(Protocol):
    """Keeps manual warehouse credit requests by code."""

    def find(self, code: str) -> ManualWarehouseCreditRequest | None: ...

    def save(self, item: ManualWarehouseCreditRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualWarehouseCreditRequest]: ...


@dataclass
class MemoryManualWarehouseCreditRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualWarehouseCreditRequest]
    order: list[str]

    def find(self, code: str) -> ManualWarehouseCreditRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualWarehouseCreditRequest) -> None:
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

    def list(self) -> list[ManualWarehouseCreditRequest]:
        out: list[ManualWarehouseCreditRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_warehouse_credit_request_store() -> ManualWarehouseCreditRequestStore:
    return MemoryManualWarehouseCreditRequestStore(items={}, order=[])


@dataclass
class CachedManualWarehouseCreditRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualWarehouseCreditRequestStore
    entries: dict[str, ManualWarehouseCreditRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualWarehouseCreditRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualWarehouseCreditRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualWarehouseCreditRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualWarehouseCreditRequest]:
        return self.inner.list()


def new_cached_manual_warehouse_credit_request_store(
    inner: MemoryManualWarehouseCreditRequestStore,
    ttl: int,
    clock: Clock,
) -> ManualWarehouseCreditRequestStore:
    return CachedManualWarehouseCreditRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualWarehouseCreditRequestQuery:
    """Selects manual warehouse credit requests. Empty fields match all."""

    name: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualWarehouseCreditRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualWarehouseCreditRequest]) -> list[ManualWarehouseCreditRequest]:
        matched: list[ManualWarehouseCreditRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_warehouse_credit_requests(
    store: ManualWarehouseCreditRequestStore,
    query: ManualWarehouseCreditRequestQuery,
) -> list[ManualWarehouseCreditRequest]:
    return query.apply(store.list())


class ManualWarehouseCreditRequestFactor(Protocol):
    """One step of the manual warehouse credit request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualWarehouseCreditRequest, value: float) -> float: ...


@dataclass
class ManualWarehouseCreditRequestSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: ManualWarehouseCreditRequest, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class CapManualWarehouseCreditRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualWarehouseCreditRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedManualWarehouseCreditRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualWarehouseCreditRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredManualWarehouseCreditRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualWarehouseCreditRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentManualWarehouseCreditRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualWarehouseCreditRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualWarehouseCreditRequestEngine:
    """Runs the manual warehouse credit request steps in order and keeps a trace of each."""

    steps: list[ManualWarehouseCreditRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualWarehouseCreditRequest) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualWarehouseCreditRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_warehouse_credit_request_engine(flags: Registry) -> ManualWarehouseCreditRequestEngine:
    return ManualWarehouseCreditRequestEngine(
        steps=[ManualWarehouseCreditRequestSampleRateOffsetAdjuster(weight=1.58), CapManualWarehouseCreditRequestAdjuster(cap=7908.0), FlaggedManualWarehouseCreditRequestAdjuster(flags=flags, flag="manual-warehouse-credit-request-batched", percent=5.7), TieredManualWarehouseCreditRequestAdjuster(bounds=[2080.0, 7152.0, 7478.0, 9177.0], rates=[0.88, 1.02, 1.0, 0.96]), PercentManualWarehouseCreditRequestAdjuster(percent=16.1)],
        trace=[],
        floor=1.8,
        ceiling=13959.0,
    )


@dataclass
class ManualWarehouseCreditRequestView:
    """How screens and exports show a manual warehouse credit request."""

    code_text: str
    name: str
    starts_at: str
    phone_text: str
    feature_name: str
    sample_rate: str
    bytes_scanned: str
    version_text: str
    rate: str
    watermark: str
    status_label: str


def to_manual_warehouse_credit_request_view(item: ManualWarehouseCreditRequest) -> ManualWarehouseCreditRequestView:
    return ManualWarehouseCreditRequestView(
        code_text=truncate(item.code, 80),
        name=truncate(item.name, 80),
        starts_at=str(item.starts_at),
        phone_text=item.phone,
        feature_name=truncate(item.feature_name, 40),
        sample_rate=format(item.sample_rate, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        version_text=str(item.version),
        rate=format(item.rate, ".2f"),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_manual_warehouse_credit_request_views(
    items: list[ManualWarehouseCreditRequest],
) -> list[ManualWarehouseCreditRequestView]:
    views: list[ManualWarehouseCreditRequestView] = []
    for item in items:
        views.append(to_manual_warehouse_credit_request_view(item))
    return views


def sum_manual_warehouse_credit_request_view(view: ManualWarehouseCreditRequestView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_sample_rate = float(view.sample_rate)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_starts_at) + parsed_sample_rate + float(parsed_bytes_scanned)


@dataclass
class ManualWarehouseCreditRequestReport:
    """Totals of manual warehouse credit requests by name."""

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


def build_manual_warehouse_credit_request_report(
    title: str,
    items: list[ManualWarehouseCreditRequest],
    clock: Clock,
) -> ManualWarehouseCreditRequestReport:
    groups: dict[str, list[ManualWarehouseCreditRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualWarehouseCreditRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return ManualWarehouseCreditRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualWarehouseCreditRequestDesk:
    """Moves manual warehouse credit requests through their life cycle and keeps a journal of what it did."""

    store: ManualWarehouseCreditRequestStore
    validator: ManualWarehouseCreditRequestValidator
    clock: Clock
    journal: list[str]
    engine: ManualWarehouseCreditRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual warehouse credit request {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualWarehouseCreditRequestStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual warehouse credit request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualWarehouseCreditRequestStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual warehouse credit request {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_manual_warehouse_credit_request_desk(
    store: ManualWarehouseCreditRequestStore,
    clock: Clock,
    flags: Registry,
) -> ManualWarehouseCreditRequestDesk:
    return ManualWarehouseCreditRequestDesk(
        store=store,
        validator=default_manual_warehouse_credit_request_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_warehouse_credit_request_engine(flags),
    )


def manual_warehouse_credit_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_manual_warehouse_credit_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
