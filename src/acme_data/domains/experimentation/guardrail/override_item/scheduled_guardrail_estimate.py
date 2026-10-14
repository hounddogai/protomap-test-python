"""Scheduled guardrail estimates: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ScheduledGuardrailEstimateStatus(StrEnum):
    """Where a scheduled guardrail estimate is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledGuardrailEstimate:
    """The record of a scheduled guardrail estimate and its current status."""

    code: str
    title: str
    accuracy: float
    ratio: float
    job_id: str
    duration_minutes: int
    owner_id: str
    name: str
    capacity: int
    status: ScheduledGuardrailEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledGuardrailEstimateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledGuardrailEstimateStatus) -> bool:
        match self.status:
            case ScheduledGuardrailEstimateStatus.NEW:
                return next_ == ScheduledGuardrailEstimateStatus.QUEUED or next_ == ScheduledGuardrailEstimateStatus.DONE
            case ScheduledGuardrailEstimateStatus.QUEUED:
                match next_:
                    case ScheduledGuardrailEstimateStatus.DONE | ScheduledGuardrailEstimateStatus.FAILED:
                        return True
                return False
            case ScheduledGuardrailEstimateStatus.RUNNING:
                return next_ == ScheduledGuardrailEstimateStatus.DONE or next_ == ScheduledGuardrailEstimateStatus.FAILED
            case ScheduledGuardrailEstimateStatus.DONE:
                match next_:
                    case ScheduledGuardrailEstimateStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledGuardrailEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled guardrail estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled guardrail estimate'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.duration_minutes) * self.accuracy, 2)

    def copy(self) -> ScheduledGuardrailEstimate:
        return ScheduledGuardrailEstimate(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            ratio=self.ratio,
            job_id=self.job_id,
            duration_minutes=self.duration_minutes,
            owner_id=self.owner_id,
            name=self.name,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_guardrail_estimate(code: str, title: str) -> ScheduledGuardrailEstimate:
    """Starts a scheduled guardrail estimate in status new."""
    return ScheduledGuardrailEstimate(
        code=code,
        title=title,
        accuracy=0.0,
        ratio=0.0,
        job_id="",
        duration_minutes=0,
        owner_id="",
        name="",
        capacity=0,
        status=ScheduledGuardrailEstimateStatus.NEW,
    )


class ScheduledGuardrailEstimateRule(Protocol):
    """A rule a scheduled guardrail estimate must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledGuardrailEstimate) -> list[str]: ...


@dataclass
class ScheduledGuardrailEstimateAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledGuardrailEstimate) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class ScheduledGuardrailEstimateCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledGuardrailEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledGuardrailEstimateJobIdLengthRule:
    max_length: int

    def check(self, item: ScheduledGuardrailEstimate) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledGuardrailEstimateTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledGuardrailEstimate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledGuardrailEstimateValidator:
    """Runs every rule of a scheduled guardrail estimate."""

    rules: list[ScheduledGuardrailEstimateRule]

    def validate(self, item: ScheduledGuardrailEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledGuardrailEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledGuardrailEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_guardrail_estimate_validator() -> ScheduledGuardrailEstimateValidator:
    return ScheduledGuardrailEstimateValidator(
        rules=[ScheduledGuardrailEstimateAccuracyRangeRule(min=0.0, max=1899.3), ScheduledGuardrailEstimateCodeLengthRule(max_length=3600), ScheduledGuardrailEstimateJobIdLengthRule(max_length=80), ScheduledGuardrailEstimateTitleLengthRule(max_length=32)],
    )


class ScheduledGuardrailEstimateStore(Protocol):
    """Keeps scheduled guardrail estimates by code."""

    def find(self, code: str) -> ScheduledGuardrailEstimate | None: ...

    def save(self, item: ScheduledGuardrailEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledGuardrailEstimate]: ...


@dataclass
class MemoryScheduledGuardrailEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledGuardrailEstimate]
    order: list[str]

    def find(self, code: str) -> ScheduledGuardrailEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledGuardrailEstimate) -> None:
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

    def list(self) -> list[ScheduledGuardrailEstimate]:
        out: list[ScheduledGuardrailEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_guardrail_estimate_store() -> ScheduledGuardrailEstimateStore:
    return MemoryScheduledGuardrailEstimateStore(items={}, order=[])


@dataclass
class CachedScheduledGuardrailEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledGuardrailEstimateStore
    entries: dict[str, ScheduledGuardrailEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledGuardrailEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledGuardrailEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledGuardrailEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledGuardrailEstimate]:
        return self.inner.list()


def new_cached_scheduled_guardrail_estimate_store(
    inner: MemoryScheduledGuardrailEstimateStore,
    ttl: int,
    clock: Clock,
) -> ScheduledGuardrailEstimateStore:
    return CachedScheduledGuardrailEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledGuardrailEstimateQuery:
    """Selects scheduled guardrail estimates. Empty fields match all."""

    title: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledGuardrailEstimate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledGuardrailEstimate]) -> list[ScheduledGuardrailEstimate]:
        matched: list[ScheduledGuardrailEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_guardrail_estimates(
    store: ScheduledGuardrailEstimateStore,
    query: ScheduledGuardrailEstimateQuery,
) -> list[ScheduledGuardrailEstimate]:
    return query.apply(store.list())


@dataclass
class ScheduledGuardrailEstimateView:
    """How screens and exports show a scheduled guardrail estimate."""

    code_text: str
    title: str
    accuracy: str
    ratio_text: str
    job_id: str
    duration_minutes: str
    owner_id: str
    name: str
    capacity: str
    status_label: str


def to_scheduled_guardrail_estimate_view(item: ScheduledGuardrailEstimate) -> ScheduledGuardrailEstimateView:
    return ScheduledGuardrailEstimateView(
        code_text=truncate(item.code, 120),
        title=truncate(item.title, 120),
        accuracy=format(item.accuracy, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        job_id=item.job_id,
        duration_minutes=str(item.duration_minutes),
        owner_id=item.owner_id,
        name=item.name,
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_guardrail_estimate_views(
    items: list[ScheduledGuardrailEstimate],
) -> list[ScheduledGuardrailEstimateView]:
    views: list[ScheduledGuardrailEstimateView] = []
    for item in items:
        views.append(to_scheduled_guardrail_estimate_view(item))
    return views


def sum_scheduled_guardrail_estimate_view(view: ScheduledGuardrailEstimateView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_ratio = float(view.ratio_text)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_accuracy + parsed_ratio + float(parsed_duration_minutes)


@dataclass
class ScheduledGuardrailEstimateDesk:
    """Moves scheduled guardrail estimates through their life cycle and keeps a journal of what it did."""

    store: ScheduledGuardrailEstimateStore
    validator: ScheduledGuardrailEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled guardrail estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledGuardrailEstimateStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled guardrail estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledGuardrailEstimateStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_scheduled_guardrail_estimate_desk(
    store: ScheduledGuardrailEstimateStore,
    clock: Clock,
) -> ScheduledGuardrailEstimateDesk:
    return ScheduledGuardrailEstimateDesk(
        store=store,
        validator=default_scheduled_guardrail_estimate_validator(),
        clock=clock,
        journal=[],
    )


def classify_scheduled_guardrail_estimate(score: float) -> str:
    """Names the band a scheduled guardrail estimate score falls in."""
    if score < 14.9:
        return "watch"
    if score < 18.9:
        return "medium"
    if score < 34.2:
        return "low"
    return "critical"


def scheduled_guardrail_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.09
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_scheduled_guardrail_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-guardrail-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_scheduled_guardrail_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
