"""Audit estimates: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AuditEstimateStatus(StrEnum):
    """Where a audit estimate is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AuditEstimate:
    """One audit estimate, with what the planners need to act on it."""

    code: str
    name: str
    row_count: int
    limit: int
    feature_name: str
    status: AuditEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditEstimateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AuditEstimateStatus) -> bool:
        match self.status:
            case AuditEstimateStatus.PLANNED:
                match next_:
                    case AuditEstimateStatus.IN_PROGRESS:
                        return True
                return False
            case AuditEstimateStatus.SCHEDULED:
                return next_ == AuditEstimateStatus.COMPLETED or next_ == AuditEstimateStatus.CANCELLED
            case AuditEstimateStatus.IN_PROGRESS:
                return next_ == AuditEstimateStatus.COMPLETED or next_ == AuditEstimateStatus.CANCELLED
            case AuditEstimateStatus.COMPLETED:
                return next_ == AuditEstimateStatus.CANCELLED
        return False

    def move_to(self, next_: AuditEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'audit estimate'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.row_count) * float(self.limit), 2)

    def copy(self) -> AuditEstimate:
        return AuditEstimate(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            limit=self.limit,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_audit_estimate(code: str, name: str) -> AuditEstimate:
    """Starts a audit estimate in status planned."""
    return AuditEstimate(
        code=code,
        name=name,
        row_count=0,
        limit=0,
        feature_name="",
        status=AuditEstimateStatus.PLANNED,
    )


class AuditEstimateRule(Protocol):
    """A rule a audit estimate must pass. Check returns its problems, or none."""

    def check(self, item: AuditEstimate) -> list[str]: ...


@dataclass
class AuditEstimateCodeLengthRule:
    max_length: int

    def check(self, item: AuditEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditEstimateNameLengthRule:
    max_length: int

    def check(self, item: AuditEstimate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditEstimateRequiredCodeRule:
    message: str

    def check(self, item: AuditEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditEstimateValidator:
    """Runs every rule of a audit estimate."""

    rules: list[AuditEstimateRule]

    def validate(self, item: AuditEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_estimate_validator() -> AuditEstimateValidator:
    return AuditEstimateValidator(
        rules=[AuditEstimateCodeLengthRule(max_length=16), AuditEstimateNameLengthRule(max_length=64), AuditEstimateRequiredCodeRule(message="audit estimate needs this field")],
    )


class AuditEstimateStore(Protocol):
    """Keeps audit estimates by code."""

    def find(self, code: str) -> AuditEstimate | None: ...

    def save(self, item: AuditEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditEstimate]: ...


@dataclass
class MemoryAuditEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditEstimate]
    order: list[str]

    def find(self, code: str) -> AuditEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditEstimate) -> None:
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

    def list(self) -> list[AuditEstimate]:
        out: list[AuditEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_estimate_store() -> AuditEstimateStore:
    return MemoryAuditEstimateStore(items={}, order=[])


@dataclass
class CachedAuditEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditEstimateStore
    entries: dict[str, AuditEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditEstimate]:
        return self.inner.list()


def new_cached_audit_estimate_store(inner: MemoryAuditEstimateStore, ttl: int, clock: Clock) -> AuditEstimateStore:
    return CachedAuditEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditEstimateQuery:
    """Selects audit estimates. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: AuditEstimate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditEstimate]) -> list[AuditEstimate]:
        matched: list[AuditEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_estimates(store: AuditEstimateStore, query: AuditEstimateQuery) -> list[AuditEstimate]:
    return query.apply(store.list())


@dataclass
class AuditEstimateView:
    """How screens and exports show a audit estimate."""

    code: str
    name_text: str
    row_count_text: str
    limit: str
    feature_name_text: str
    status_label: str


def to_audit_estimate_view(item: AuditEstimate) -> AuditEstimateView:
    return AuditEstimateView(
        code=item.code,
        name_text=item.name,
        row_count_text=str(item.row_count),
        limit=str(item.limit),
        feature_name_text=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_audit_estimate_views(items: list[AuditEstimate]) -> list[AuditEstimateView]:
    views: list[AuditEstimateView] = []
    for item in items:
        views.append(to_audit_estimate_view(item))
    return views


def sum_audit_estimate_view(view: AuditEstimateView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_limit = int(view.limit)
    return float(parsed_row_count) + float(parsed_limit)


@dataclass
class AuditEstimateReport:
    """Totals of audit estimates by name."""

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


def build_audit_estimate_report(title: str, items: list[AuditEstimate], clock: Clock) -> AuditEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return AuditEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def audit_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1068.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1068.0:
            break
        spent += amount
        accepted += 1
    return accepted


def audit_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_audit_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("audit-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
