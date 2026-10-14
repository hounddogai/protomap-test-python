"""Experiment adjustments: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ExperimentAdjustmentStatus(StrEnum):
    """Where a experiment adjustment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExperimentAdjustment:
    """A experiment adjustment as the experiment team keeps it."""

    code: str
    name: str
    watermark: int
    channel: str
    freshness_hours: int
    job_id: str
    revision: int
    partition: str
    description: str
    discount: float
    category: str
    status: ExperimentAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentAdjustmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExperimentAdjustmentStatus) -> bool:
        match self.status:
            case ExperimentAdjustmentStatus.PLANNED:
                return next_ == ExperimentAdjustmentStatus.SCHEDULED or next_ == ExperimentAdjustmentStatus.IN_PROGRESS
            case ExperimentAdjustmentStatus.SCHEDULED:
                return next_ == ExperimentAdjustmentStatus.COMPLETED
            case ExperimentAdjustmentStatus.IN_PROGRESS:
                match next_:
                    case ExperimentAdjustmentStatus.COMPLETED | ExperimentAdjustmentStatus.CANCELLED:
                        return True
                return False
            case ExperimentAdjustmentStatus.COMPLETED:
                return next_ == ExperimentAdjustmentStatus.CANCELLED
        return False

    def move_to(self, next_: ExperimentAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_volume(self) -> float:
        return round(float(self.freshness_hours) * float(self.watermark), 2)

    def copy(self) -> ExperimentAdjustment:
        return ExperimentAdjustment(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            channel=self.channel,
            freshness_hours=self.freshness_hours,
            job_id=self.job_id,
            revision=self.revision,
            partition=self.partition,
            description=self.description,
            discount=self.discount,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_experiment_adjustment(code: str, name: str) -> ExperimentAdjustment:
    """Starts a experiment adjustment in status planned."""
    return ExperimentAdjustment(
        code=code,
        name=name,
        watermark=0,
        channel="",
        freshness_hours=0,
        job_id="",
        revision=0,
        partition="",
        description="",
        discount=0.0,
        category="",
        status=ExperimentAdjustmentStatus.PLANNED,
    )


class ExperimentAdjustmentRule(Protocol):
    """A rule a experiment adjustment must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentAdjustment) -> list[str]: ...


@dataclass
class ExperimentAdjustmentAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: ExperimentAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is above maximum"]
        return []


@dataclass
class ExperimentAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: ExperimentAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExperimentAdjustmentJobIdLengthRule:
    max_length: int

    def check(self, item: ExperimentAdjustment) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentAdjustmentRequiredChannelRule:
    message: str

    def check(self, item: ExperimentAdjustment) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentAdjustmentChannelLengthRule:
    max_length: int

    def check(self, item: ExperimentAdjustment) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: ExperimentAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentAdjustmentValidator:
    """Runs every rule of a experiment adjustment."""

    rules: list[ExperimentAdjustmentRule]

    def validate(self, item: ExperimentAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExperimentAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_adjustment_validator() -> ExperimentAdjustmentValidator:
    return ExperimentAdjustmentValidator(
        rules=[ExperimentAdjustmentAllowedCategoryRule(allowed=[]), ExperimentAdjustmentCodePrefixRule(prefix="X"), ExperimentAdjustmentJobIdLengthRule(max_length=86400), ExperimentAdjustmentRequiredChannelRule(message="experiment adjustment needs an entry"), ExperimentAdjustmentChannelLengthRule(max_length=255), ExperimentAdjustmentRequiredCodeRule(message="experiment adjustment needs an entry")],
    )


class ExperimentAdjustmentStore(Protocol):
    """Keeps experiment adjustments by code."""

    def find(self, code: str) -> ExperimentAdjustment | None: ...

    def save(self, item: ExperimentAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentAdjustment]: ...


@dataclass
class MemoryExperimentAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentAdjustment]
    order: list[str]

    def find(self, code: str) -> ExperimentAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentAdjustment) -> None:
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

    def list(self) -> list[ExperimentAdjustment]:
        out: list[ExperimentAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_adjustment_store() -> ExperimentAdjustmentStore:
    return MemoryExperimentAdjustmentStore(items={}, order=[])


@dataclass
class CachedExperimentAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentAdjustmentStore
    entries: dict[str, ExperimentAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentAdjustment]:
        return self.inner.list()


def new_cached_experiment_adjustment_store(
    inner: MemoryExperimentAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> ExperimentAdjustmentStore:
    return CachedExperimentAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExperimentAdjustmentQuery:
    """Selects experiment adjustments. Empty fields match all."""

    channel: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentAdjustment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentAdjustment]) -> list[ExperimentAdjustment]:
        matched: list[ExperimentAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_adjustments(
    store: ExperimentAdjustmentStore,
    query: ExperimentAdjustmentQuery,
) -> list[ExperimentAdjustment]:
    return query.apply(store.list())


@dataclass
class ExperimentAdjustmentView:
    """How screens and exports show a experiment adjustment."""

    code: str
    name: str
    watermark: str
    channel: str
    freshness_hours_text: str
    job_id: str
    revision_text: str
    partition_text: str
    description_text: str
    discount: str
    category_text: str
    status_label: str


def to_experiment_adjustment_view(item: ExperimentAdjustment) -> ExperimentAdjustmentView:
    return ExperimentAdjustmentView(
        code=truncate(item.code, 120),
        name=truncate(item.name, 64),
        watermark=str(item.watermark),
        channel=truncate(item.channel, 80),
        freshness_hours_text=str(item.freshness_hours),
        job_id=truncate(item.job_id, 40),
        revision_text=str(item.revision),
        partition_text=item.partition,
        description_text=truncate(item.description, 120),
        discount=format(item.discount, ".2f"),
        category_text=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_experiment_adjustment_views(items: list[ExperimentAdjustment]) -> list[ExperimentAdjustmentView]:
    views: list[ExperimentAdjustmentView] = []
    for item in items:
        views.append(to_experiment_adjustment_view(item))
    return views


def sum_experiment_adjustment_view(view: ExperimentAdjustmentView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_revision = int(view.revision_text)
    return float(parsed_watermark) + float(parsed_freshness_hours) + float(parsed_revision)


def probe_experiment_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("experiment-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_experiment_adjustment_code(code: str) -> str:
    """Puts a experiment adjustment code in its canonical EA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EA-"):
        return clean
    return f"EA-{clean.replace(' ', '-')}"


def experiment_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
