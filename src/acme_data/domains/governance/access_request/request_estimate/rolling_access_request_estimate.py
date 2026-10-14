"""Rolling access request estimates: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.variance.default_audit_metric import normalize_default_audit_metric_code
from acme_data.domains.governance.audit.variance.weighted_audit_rollup import WeightedAuditRollup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingAccessRequestEstimateStatus(StrEnum):
    """Where a rolling access request estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingAccessRequestEstimate:
    """A rolling access request estimate. Its code is unique within a tenant."""

    code: str
    title: str
    capacity: int
    duration_minutes: int
    category: str
    country: str
    window_days: int
    drift: float
    rate: float
    name: str
    attempts: int
    status: RollingAccessRequestEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingAccessRequestEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingAccessRequestEstimateStatus) -> bool:
        match self.status:
            case RollingAccessRequestEstimateStatus.OPEN:
                return next_ == RollingAccessRequestEstimateStatus.RESOLVED or next_ == RollingAccessRequestEstimateStatus.ARCHIVED
            case RollingAccessRequestEstimateStatus.IN_REVIEW:
                return next_ == RollingAccessRequestEstimateStatus.RESOLVED or next_ == RollingAccessRequestEstimateStatus.ARCHIVED
            case RollingAccessRequestEstimateStatus.RESOLVED:
                return next_ == RollingAccessRequestEstimateStatus.REOPENED
            case RollingAccessRequestEstimateStatus.REOPENED:
                match next_:
                    case RollingAccessRequestEstimateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingAccessRequestEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling access request estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling access request estimate'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.attempts) * self.rate, 2)

    def copy(self) -> RollingAccessRequestEstimate:
        return RollingAccessRequestEstimate(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            duration_minutes=self.duration_minutes,
            category=self.category,
            country=self.country,
            window_days=self.window_days,
            drift=self.drift,
            rate=self.rate,
            name=self.name,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_rolling_access_request_estimate(code: str, title: str) -> RollingAccessRequestEstimate:
    """Starts a rolling access request estimate in status open."""
    return RollingAccessRequestEstimate(
        code=code,
        title=title,
        capacity=0,
        duration_minutes=0,
        category="",
        country="",
        window_days=0,
        drift=0.0,
        rate=0.0,
        name="",
        attempts=0,
        status=RollingAccessRequestEstimateStatus.OPEN,
    )


class RollingAccessRequestEstimateRule(Protocol):
    """A rule a rolling access request estimate must pass. Check returns its problems, or none."""

    def check(self, item: RollingAccessRequestEstimate) -> list[str]: ...


@dataclass
class RollingAccessRequestEstimateCategoryLengthRule:
    max_length: int

    def check(self, item: RollingAccessRequestEstimate) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingAccessRequestEstimateTitleLengthRule:
    max_length: int

    def check(self, item: RollingAccessRequestEstimate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingAccessRequestEstimateDriftRangeRule:
    min: float
    max: float

    def check(self, item: RollingAccessRequestEstimate) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingAccessRequestEstimateValidator:
    """Runs every rule of a rolling access request estimate."""

    rules: list[RollingAccessRequestEstimateRule]

    def validate(self, item: RollingAccessRequestEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingAccessRequestEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingAccessRequestEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_access_request_estimate_validator() -> RollingAccessRequestEstimateValidator:
    return RollingAccessRequestEstimateValidator(
        rules=[RollingAccessRequestEstimateCategoryLengthRule(max_length=86400), RollingAccessRequestEstimateTitleLengthRule(max_length=120), RollingAccessRequestEstimateDriftRangeRule(min=7.9, max=3532.8)],
    )


class RollingAccessRequestEstimateStore(Protocol):
    """Keeps rolling access request estimates by code."""

    def find(self, code: str) -> RollingAccessRequestEstimate | None: ...

    def save(self, item: RollingAccessRequestEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingAccessRequestEstimate]: ...


@dataclass
class MemoryRollingAccessRequestEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingAccessRequestEstimate]
    order: list[str]

    def find(self, code: str) -> RollingAccessRequestEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingAccessRequestEstimate) -> None:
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

    def list(self) -> list[RollingAccessRequestEstimate]:
        out: list[RollingAccessRequestEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_access_request_estimate_store() -> RollingAccessRequestEstimateStore:
    return MemoryRollingAccessRequestEstimateStore(items={}, order=[])


@dataclass
class CachedRollingAccessRequestEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingAccessRequestEstimateStore
    entries: dict[str, RollingAccessRequestEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingAccessRequestEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingAccessRequestEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingAccessRequestEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingAccessRequestEstimate]:
        return self.inner.list()


def new_cached_rolling_access_request_estimate_store(
    inner: MemoryRollingAccessRequestEstimateStore,
    ttl: int,
    clock: Clock,
) -> RollingAccessRequestEstimateStore:
    return CachedRollingAccessRequestEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingAccessRequestEstimateQuery:
    """Selects rolling access request estimates. Empty fields match all."""

    category: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingAccessRequestEstimate) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingAccessRequestEstimate]) -> list[RollingAccessRequestEstimate]:
        matched: list[RollingAccessRequestEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_access_request_estimates(
    store: RollingAccessRequestEstimateStore,
    query: RollingAccessRequestEstimateQuery,
) -> list[RollingAccessRequestEstimate]:
    return query.apply(store.list())


@dataclass
class RollingAccessRequestEstimateView:
    """How screens and exports show a rolling access request estimate."""

    code: str
    title_text: str
    capacity: str
    duration_minutes: str
    category: str
    country: str
    window_days: str
    drift: str
    rate_text: str
    name: str
    attempts: str
    status_label: str


def to_rolling_access_request_estimate_view(item: RollingAccessRequestEstimate) -> RollingAccessRequestEstimateView:
    return RollingAccessRequestEstimateView(
        code=item.code,
        title_text=item.title,
        capacity=str(item.capacity),
        duration_minutes=str(item.duration_minutes),
        category=item.category,
        country=item.country,
        window_days=str(item.window_days),
        drift=format(item.drift, ".2f"),
        rate_text=format(item.rate, ".2f"),
        name=item.name,
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_access_request_estimate_views(
    items: list[RollingAccessRequestEstimate],
) -> list[RollingAccessRequestEstimateView]:
    views: list[RollingAccessRequestEstimateView] = []
    for item in items:
        views.append(to_rolling_access_request_estimate_view(item))
    return views


def sum_rolling_access_request_estimate_view(view: RollingAccessRequestEstimateView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_window_days = int(view.window_days)
    return float(parsed_capacity) + float(parsed_duration_minutes) + float(parsed_window_days)


@dataclass
class RollingAccessRequestEstimateWorkflow:
    """Moves rolling access request estimates through their life cycle and keeps a journal of what it did."""

    store: RollingAccessRequestEstimateStore
    validator: RollingAccessRequestEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling access request estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingAccessRequestEstimateStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling access request estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingAccessRequestEstimateStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_rolling_access_request_estimate_workflow(
    store: RollingAccessRequestEstimateStore,
    clock: Clock,
) -> RollingAccessRequestEstimateWorkflow:
    return RollingAccessRequestEstimateWorkflow(
        store=store,
        validator=default_rolling_access_request_estimate_validator(),
        clock=clock,
        journal=[],
    )


def rolling_access_request_estimate_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_rolling_access_request_estimate_code(code: str) -> str:
    """Puts a rolling access request estimate code in its canonical RARE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RARE-"):
        return clean
    return f"RARE-{clean.replace(' ', '-')}"


def probe_rolling_access_request_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-access-request-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_access_request_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26605.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26605.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_weighted_audit_rollups_for_estimate(items: list[WeightedAuditRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_rolling_access_request_estimates_from_rollup(
    items: list[WeightedAuditRollup],
) -> list[RollingAccessRequestEstimate]:
    out: list[RollingAccessRequestEstimate] = []
    for item in items:
        derived = new_rolling_access_request_estimate(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def split_rolling_access_request_estimate(item: RollingAccessRequestEstimate) -> str:
    return normalize_default_audit_metric_code(item.code)
