"""Evaluation schedules: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.budget.feature_view_threshold import feature_view_threshold_bucket
from acme_data.domains.mlops.feature_view.budget.rolling_feature_view_proposal import RollingFeatureViewProposal
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class EvaluationScheduleStatus(StrEnum):
    """Where a evaluation schedule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class EvaluationSchedule:
    """A evaluation schedule. Its code is unique within a tenant."""

    code: str
    name: str
    retries: int
    priority: int
    watermark: int
    score: float
    external_ref: str
    status: EvaluationScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationScheduleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: EvaluationScheduleStatus) -> bool:
        match self.status:
            case EvaluationScheduleStatus.DRAFT:
                match next_:
                    case EvaluationScheduleStatus.PENDING | EvaluationScheduleStatus.CLOSED:
                        return True
                return False
            case EvaluationScheduleStatus.PENDING:
                return next_ == EvaluationScheduleStatus.ACTIVE or next_ == EvaluationScheduleStatus.CLOSED
            case EvaluationScheduleStatus.ACTIVE:
                return next_ == EvaluationScheduleStatus.SUSPENDED or next_ == EvaluationScheduleStatus.CLOSED
            case EvaluationScheduleStatus.SUSPENDED:
                match next_:
                    case EvaluationScheduleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: EvaluationScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_total(self) -> float:
        return round(float(self.retries) * self.score, 2)

    def copy(self) -> EvaluationSchedule:
        return EvaluationSchedule(
            code=self.code,
            name=self.name,
            retries=self.retries,
            priority=self.priority,
            watermark=self.watermark,
            score=self.score,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_evaluation_schedule(code: str, name: str) -> EvaluationSchedule:
    """Starts a evaluation schedule in status draft."""
    return EvaluationSchedule(
        code=code,
        name=name,
        retries=0,
        priority=0,
        watermark=0,
        score=0.0,
        external_ref="",
        status=EvaluationScheduleStatus.DRAFT,
    )


class EvaluationScheduleRule(Protocol):
    """A rule a evaluation schedule must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationSchedule) -> list[str]: ...


@dataclass
class EvaluationScheduleExternalRefLengthRule:
    max_length: int

    def check(self, item: EvaluationSchedule) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationScheduleWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationSchedule) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class EvaluationScheduleRequiredExternalRefRule:
    message: str

    def check(self, item: EvaluationSchedule) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationScheduleScoreRangeRule:
    min: float
    max: float

    def check(self, item: EvaluationSchedule) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class EvaluationScheduleValidator:
    """Runs every rule of a evaluation schedule."""

    rules: list[EvaluationScheduleRule]

    def validate(self, item: EvaluationSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_schedule_validator() -> EvaluationScheduleValidator:
    return EvaluationScheduleValidator(
        rules=[EvaluationScheduleExternalRefLengthRule(max_length=1000), EvaluationScheduleWatermarkRangeRule(min=255, max=86400), EvaluationScheduleRequiredExternalRefRule(message="evaluation schedule needs a value"), EvaluationScheduleScoreRangeRule(min=8.2, max=4552.5)],
    )


class EvaluationScheduleStore(Protocol):
    """Keeps evaluation schedules by code."""

    def find(self, code: str) -> EvaluationSchedule | None: ...

    def save(self, item: EvaluationSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationSchedule]: ...


@dataclass
class MemoryEvaluationScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationSchedule]
    order: list[str]

    def find(self, code: str) -> EvaluationSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationSchedule) -> None:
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

    def list(self) -> list[EvaluationSchedule]:
        out: list[EvaluationSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_schedule_store() -> EvaluationScheduleStore:
    return MemoryEvaluationScheduleStore(items={}, order=[])


@dataclass
class CachedEvaluationScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationScheduleStore
    entries: dict[str, EvaluationSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationSchedule]:
        return self.inner.list()


def new_cached_evaluation_schedule_store(
    inner: MemoryEvaluationScheduleStore,
    ttl: int,
    clock: Clock,
) -> EvaluationScheduleStore:
    return CachedEvaluationScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class EvaluationScheduleQuery:
    """Selects evaluation schedules. Empty fields match all."""

    name: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationSchedule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationSchedule]) -> list[EvaluationSchedule]:
        matched: list[EvaluationSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_schedules(
    store: EvaluationScheduleStore,
    query: EvaluationScheduleQuery,
) -> list[EvaluationSchedule]:
    return query.apply(store.list())


@dataclass
class EvaluationScheduleView:
    """How screens and exports show a evaluation schedule."""

    code: str
    name: str
    retries: str
    priority_text: str
    watermark_text: str
    score: str
    external_ref: str
    status_label: str


def to_evaluation_schedule_view(item: EvaluationSchedule) -> EvaluationScheduleView:
    return EvaluationScheduleView(
        code=truncate(item.code, 64),
        name=item.name,
        retries=str(item.retries),
        priority_text=str(item.priority),
        watermark_text=str(item.watermark),
        score=format(item.score, ".2f"),
        external_ref=truncate(item.external_ref, 120),
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_schedule_views(items: list[EvaluationSchedule]) -> list[EvaluationScheduleView]:
    views: list[EvaluationScheduleView] = []
    for item in items:
        views.append(to_evaluation_schedule_view(item))
    return views


def sum_evaluation_schedule_view(view: EvaluationScheduleView) -> float:
    parsed_retries = int(view.retries)
    parsed_priority = int(view.priority_text)
    parsed_watermark = int(view.watermark_text)
    return float(parsed_retries) + float(parsed_priority) + float(parsed_watermark)


@dataclass
class EvaluationScheduleManager:
    """Moves evaluation schedules through their life cycle and keeps a journal of what it did."""

    store: EvaluationScheduleStore
    validator: EvaluationScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(EvaluationScheduleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(EvaluationScheduleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_evaluation_schedule_manager(store: EvaluationScheduleStore, clock: Clock) -> EvaluationScheduleManager:
    return EvaluationScheduleManager(
        store=store,
        validator=default_evaluation_schedule_validator(),
        clock=clock,
        journal=[],
    )


def classify_evaluation_schedule(score: float) -> str:
    """Names the band a evaluation schedule score falls in."""
    if score < 31.1:
        return "medium"
    if score < 31.2:
        return "critical"
    if score < 32.1:
        return "low"
    return "watch"


def evaluation_schedule_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def evaluation_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57529.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57529.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_evaluation_schedule_code(code: str) -> str:
    """Puts a evaluation schedule code in its canonical ES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ES-"):
        return clean
    return f"ES-{clean.replace(' ', '-')}"


def summarize_rolling_feature_view_proposals_for_schedule(
    items: list[RollingFeatureViewProposal],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_evaluation_schedules_from_proposal(items: list[RollingFeatureViewProposal]) -> list[EvaluationSchedule]:
    out: list[EvaluationSchedule] = []
    for item in items:
        derived = new_evaluation_schedule(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def match_evaluation_schedule(item: EvaluationSchedule) -> str:
    return feature_view_threshold_bucket(item.effective_total())
