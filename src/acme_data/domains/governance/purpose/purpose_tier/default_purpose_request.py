"""Default purpose requests: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.audit_profile.adaptive_audit_budget import AdaptiveAuditBudget
from acme_data.domains.governance.audit.audit_profile.regional_audit_preference import (
    regional_audit_preference_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultPurposeRequestStatus(StrEnum):
    """Where a default purpose request is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultPurposeRequest:
    """The record of a default purpose request and its current status."""

    code: str
    title: str
    ceiling: float
    reviewer: str
    capacity: int
    name: str
    schema_version: int
    window_days: int
    status: DefaultPurposeRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultPurposeRequestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultPurposeRequestStatus) -> bool:
        match self.status:
            case DefaultPurposeRequestStatus.CREATED:
                match next_:
                    case DefaultPurposeRequestStatus.VALIDATED | DefaultPurposeRequestStatus.PUBLISHED:
                        return True
                return False
            case DefaultPurposeRequestStatus.VALIDATED:
                return next_ == DefaultPurposeRequestStatus.PUBLISHED or next_ == DefaultPurposeRequestStatus.RETIRED
            case DefaultPurposeRequestStatus.PUBLISHED:
                match next_:
                    case DefaultPurposeRequestStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultPurposeRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default purpose request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_total(self) -> float:
        return round(self.ceiling * float(self.schema_version), 2)

    def copy(self) -> DefaultPurposeRequest:
        return DefaultPurposeRequest(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            reviewer=self.reviewer,
            capacity=self.capacity,
            name=self.name,
            schema_version=self.schema_version,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_purpose_request(code: str, title: str) -> DefaultPurposeRequest:
    """Starts a default purpose request in status created."""
    return DefaultPurposeRequest(
        code=code,
        title=title,
        ceiling=0.0,
        reviewer="",
        capacity=0,
        name="",
        schema_version=0,
        window_days=0,
        status=DefaultPurposeRequestStatus.CREATED,
    )


class DefaultPurposeRequestRule(Protocol):
    """A rule a default purpose request must pass. Check returns its problems, or none."""

    def check(self, item: DefaultPurposeRequest) -> list[str]: ...


@dataclass
class DefaultPurposeRequestCodeLengthRule:
    max_length: int

    def check(self, item: DefaultPurposeRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultPurposeRequestCodePrefixRule:
    prefix: str

    def check(self, item: DefaultPurposeRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultPurposeRequestRequiredNameRule:
    message: str

    def check(self, item: DefaultPurposeRequest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultPurposeRequestRequiredTitleRule:
    message: str

    def check(self, item: DefaultPurposeRequest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultPurposeRequestValidator:
    """Runs every rule of a default purpose request."""

    rules: list[DefaultPurposeRequestRule]

    def validate(self, item: DefaultPurposeRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultPurposeRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultPurposeRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_purpose_request_validator() -> DefaultPurposeRequestValidator:
    return DefaultPurposeRequestValidator(
        rules=[DefaultPurposeRequestCodeLengthRule(max_length=120), DefaultPurposeRequestCodePrefixRule(prefix="X"), DefaultPurposeRequestRequiredNameRule(message="default purpose request needs this field"), DefaultPurposeRequestRequiredTitleRule(message="default purpose request needs an entry")],
    )


class DefaultPurposeRequestStore(Protocol):
    """Keeps default purpose requests by code."""

    def find(self, code: str) -> DefaultPurposeRequest | None: ...

    def save(self, item: DefaultPurposeRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultPurposeRequest]: ...


@dataclass
class MemoryDefaultPurposeRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultPurposeRequest]
    order: list[str]

    def find(self, code: str) -> DefaultPurposeRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultPurposeRequest) -> None:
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

    def list(self) -> list[DefaultPurposeRequest]:
        out: list[DefaultPurposeRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_purpose_request_store() -> DefaultPurposeRequestStore:
    return MemoryDefaultPurposeRequestStore(items={}, order=[])


@dataclass
class CachedDefaultPurposeRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultPurposeRequestStore
    entries: dict[str, DefaultPurposeRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultPurposeRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultPurposeRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultPurposeRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultPurposeRequest]:
        return self.inner.list()


def new_cached_default_purpose_request_store(
    inner: MemoryDefaultPurposeRequestStore,
    ttl: int,
    clock: Clock,
) -> DefaultPurposeRequestStore:
    return CachedDefaultPurposeRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultPurposeRequestQuery:
    """Selects default purpose requests. Empty fields match all."""

    title: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultPurposeRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultPurposeRequest]) -> list[DefaultPurposeRequest]:
        matched: list[DefaultPurposeRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_purpose_requests(
    store: DefaultPurposeRequestStore,
    query: DefaultPurposeRequestQuery,
) -> list[DefaultPurposeRequest]:
    return query.apply(store.list())


class DefaultPurposeRequestAdjuster(Protocol):
    """One step of the default purpose request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultPurposeRequest, value: float) -> float: ...


@dataclass
class RoundingDefaultPurposeRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultPurposeRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultPurposeRequestCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: DefaultPurposeRequest, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class PercentDefaultPurposeRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultPurposeRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultPurposeRequestEngine:
    """Runs the default purpose request steps in order and keeps a trace of each."""

    steps: list[DefaultPurposeRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultPurposeRequest) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultPurposeRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_purpose_request_engine() -> DefaultPurposeRequestEngine:
    return DefaultPurposeRequestEngine(
        steps=[RoundingDefaultPurposeRequestAdjuster(step=0.05), DefaultPurposeRequestCeilingOffsetAdjuster(weight=0.09), PercentDefaultPurposeRequestAdjuster(percent=13.2)],
        trace=[],
        floor=4.9,
        ceiling=66819.0,
    )


@dataclass
class DefaultPurposeRequestReport:
    """Totals of default purpose requests by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_default_purpose_request_report(
    title: str,
    items: list[DefaultPurposeRequest],
    clock: Clock,
) -> DefaultPurposeRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return DefaultPurposeRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_default_purpose_request_code(code: str) -> str:
    """Puts a default purpose request code in its canonical DPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DPR-"):
        return clean
    return f"DPR-{clean.replace(' ', '-')}"


def default_purpose_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def probe_default_purpose_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-purpose-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_adaptive_audit_budgets_for_request(items: list[AdaptiveAuditBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_default_purpose_requests_from_budget(items: list[AdaptiveAuditBudget]) -> list[DefaultPurposeRequest]:
    out: list[DefaultPurposeRequest] = []
    for item in items:
        derived = new_default_purpose_request(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_default_purpose_request(item: DefaultPurposeRequest) -> str:
    return regional_audit_preference_bucket(item.effective_total())
