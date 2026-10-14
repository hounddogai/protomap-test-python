"""Access request adjustments: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AccessRequestAdjustmentStatus(StrEnum):
    """Where a access request adjustment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AccessRequestAdjustment:
    """The record of a access request adjustment and its current status."""

    code: str
    name: str
    label: str
    checksum: str
    source: str
    ends_at: int
    amount: float
    status: AccessRequestAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestAdjustmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestAdjustmentStatus) -> bool:
        match self.status:
            case AccessRequestAdjustmentStatus.REQUESTED:
                return next_ == AccessRequestAdjustmentStatus.REVOKED
            case AccessRequestAdjustmentStatus.GRANTED:
                return next_ == AccessRequestAdjustmentStatus.REVOKED or next_ == AccessRequestAdjustmentStatus.EXPIRED
            case AccessRequestAdjustmentStatus.REVOKED:
                return next_ == AccessRequestAdjustmentStatus.EXPIRED
        return False

    def move_to(self, next_: AccessRequestAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_volume(self) -> float:
        return round(self.amount + float(self.ends_at), 2)

    def copy(self) -> AccessRequestAdjustment:
        return AccessRequestAdjustment(
            code=self.code,
            name=self.name,
            label=self.label,
            checksum=self.checksum,
            source=self.source,
            ends_at=self.ends_at,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_access_request_adjustment(code: str, name: str) -> AccessRequestAdjustment:
    """Starts a access request adjustment in status requested."""
    return AccessRequestAdjustment(
        code=code,
        name=name,
        label="",
        checksum="",
        source="",
        ends_at=0,
        amount=0.0,
        status=AccessRequestAdjustmentStatus.REQUESTED,
    )


class AccessRequestAdjustmentRule(Protocol):
    """A rule a access request adjustment must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestAdjustment) -> list[str]: ...


@dataclass
class AccessRequestAdjustmentAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: AccessRequestAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is missing"]
        return []


@dataclass
class AccessRequestAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: AccessRequestAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestAdjustmentRequiredLabelRule:
    message: str

    def check(self, item: AccessRequestAdjustment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: AccessRequestAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AccessRequestAdjustmentChecksumLengthRule:
    max_length: int

    def check(self, item: AccessRequestAdjustment) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestAdjustmentValidator:
    """Runs every rule of a access request adjustment."""

    rules: list[AccessRequestAdjustmentRule]

    def validate(self, item: AccessRequestAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_adjustment_validator() -> AccessRequestAdjustmentValidator:
    return AccessRequestAdjustmentValidator(
        rules=[AccessRequestAdjustmentAllowedChecksumRule(allowed=["scheduled"]), AccessRequestAdjustmentRequiredCodeRule(message="access request adjustment needs this field"), AccessRequestAdjustmentRequiredLabelRule(message="access request adjustment needs this field"), AccessRequestAdjustmentCodePrefixRule(prefix="X"), AccessRequestAdjustmentChecksumLengthRule(max_length=32)],
    )


class AccessRequestAdjustmentStore(Protocol):
    """Keeps access request adjustments by code."""

    def find(self, code: str) -> AccessRequestAdjustment | None: ...

    def save(self, item: AccessRequestAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestAdjustment]: ...


@dataclass
class MemoryAccessRequestAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestAdjustment]
    order: list[str]

    def find(self, code: str) -> AccessRequestAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestAdjustment) -> None:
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

    def list(self) -> list[AccessRequestAdjustment]:
        out: list[AccessRequestAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_adjustment_store() -> AccessRequestAdjustmentStore:
    return MemoryAccessRequestAdjustmentStore(items={}, order=[])


@dataclass
class CachedAccessRequestAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestAdjustmentStore
    entries: dict[str, AccessRequestAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestAdjustment]:
        return self.inner.list()


def new_cached_access_request_adjustment_store(
    inner: MemoryAccessRequestAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestAdjustmentStore:
    return CachedAccessRequestAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestAdjustmentQuery:
    """Selects access request adjustments. Empty fields match all."""

    source: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestAdjustment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestAdjustment]) -> list[AccessRequestAdjustment]:
        matched: list[AccessRequestAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_adjustments(
    store: AccessRequestAdjustmentStore,
    query: AccessRequestAdjustmentQuery,
) -> list[AccessRequestAdjustment]:
    return query.apply(store.list())


class AccessRequestAdjustmentModifier(Protocol):
    """One step of the access request adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestAdjustment, value: float) -> float: ...


@dataclass
class CapAccessRequestAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AccessRequestAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SourceAccessRequestAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: AccessRequestAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredAccessRequestAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AccessRequestAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AccessRequestAdjustmentEngine:
    """Runs the access request adjustment steps in order and keeps a trace of each."""

    steps: list[AccessRequestAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AccessRequestAdjustment) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[AccessRequestAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_access_request_adjustment_engine() -> AccessRequestAdjustmentEngine:
    return AccessRequestAdjustmentEngine(
        steps=[CapAccessRequestAdjustmentAdjuster(cap=43223.0), SourceAccessRequestAdjustmentAdjuster(factors={"central": 0.96, "online": 0.99, "north": 1.12}), TieredAccessRequestAdjustmentAdjuster(bounds=[951.0, 1870.0, 3391.0, 7805.0], rates=[0.86, 1.07, 1.05, 1.19])],
        trace=[],
        floor=3.3,
        ceiling=39358.4,
    )


@dataclass
class AccessRequestAdjustmentView:
    """How screens and exports show a access request adjustment."""

    code: str
    name_text: str
    label_text: str
    checksum: str
    source: str
    ends_at: str
    amount: str
    status_label: str


def to_access_request_adjustment_view(item: AccessRequestAdjustment) -> AccessRequestAdjustmentView:
    return AccessRequestAdjustmentView(
        code=truncate(item.code, 40),
        name_text=item.name,
        label_text=truncate(item.label, 80),
        checksum=item.checksum,
        source=item.source,
        ends_at=str(item.ends_at),
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_access_request_adjustment_views(items: list[AccessRequestAdjustment]) -> list[AccessRequestAdjustmentView]:
    views: list[AccessRequestAdjustmentView] = []
    for item in items:
        views.append(to_access_request_adjustment_view(item))
    return views


def sum_access_request_adjustment_view(view: AccessRequestAdjustmentView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_amount = float(view.amount)
    return float(parsed_ends_at) + parsed_amount


@dataclass
class AccessRequestAdjustmentReport:
    """Totals of access request adjustments by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_access_request_adjustment_report(
    title: str,
    items: list[AccessRequestAdjustment],
    clock: Clock,
) -> AccessRequestAdjustmentReport:
    groups: dict[str, list[AccessRequestAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AccessRequestAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return AccessRequestAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_access_request_adjustment_code(code: str) -> str:
    """Puts a access request adjustment code in its canonical ARA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARA-"):
        return clean
    return f"ARA-{clean.replace(' ', '-')}"


def probe_access_request_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("access-request-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_access_request_adjustment(score: float) -> str:
    """Names the band a access request adjustment score falls in."""
    if score < 2.2:
        return "ok"
    if score < 35.9:
        return "minimal"
    if score < 39.4:
        return "critical"
    if score < 75.3:
        return "low"
    return "medium"
