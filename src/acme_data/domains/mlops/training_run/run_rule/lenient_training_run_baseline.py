"""Lenient training run baselines: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientTrainingRunBaselineStatus(StrEnum):
    """Where a lenient training run baseline is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientTrainingRunBaseline:
    """A lenient training run baseline. Its code is unique within a tenant."""

    code: str
    label: str
    sequence: int
    channel: str
    tags: list[str]
    status: LenientTrainingRunBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientTrainingRunBaselineStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientTrainingRunBaselineStatus) -> bool:
        match self.status:
            case LenientTrainingRunBaselineStatus.CREATED:
                match next_:
                    case LenientTrainingRunBaselineStatus.VALIDATED:
                        return True
                return False
            case LenientTrainingRunBaselineStatus.VALIDATED:
                match next_:
                    case LenientTrainingRunBaselineStatus.PUBLISHED:
                        return True
                return False
            case LenientTrainingRunBaselineStatus.PUBLISHED:
                return next_ == LenientTrainingRunBaselineStatus.RETIRED
        return False

    def move_to(self, next_: LenientTrainingRunBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient training run baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'lenient training run baseline'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.sequence)

    def copy(self) -> LenientTrainingRunBaseline:
        return LenientTrainingRunBaseline(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            channel=self.channel,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_lenient_training_run_baseline(code: str, label: str) -> LenientTrainingRunBaseline:
    """Starts a lenient training run baseline in status created."""
    return LenientTrainingRunBaseline(
        code=code,
        label=label,
        sequence=0,
        channel="",
        tags=[],
        status=LenientTrainingRunBaselineStatus.CREATED,
    )


class LenientTrainingRunBaselineRule(Protocol):
    """A rule a lenient training run baseline must pass. Check returns its problems, or none."""

    def check(self, item: LenientTrainingRunBaseline) -> list[str]: ...


@dataclass
class LenientTrainingRunBaselineLabelLengthRule:
    max_length: int

    def check(self, item: LenientTrainingRunBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientTrainingRunBaselineRequiredLabelRule:
    message: str

    def check(self, item: LenientTrainingRunBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTrainingRunBaselineCodePrefixRule:
    prefix: str

    def check(self, item: LenientTrainingRunBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientTrainingRunBaselineValidator:
    """Runs every rule of a lenient training run baseline."""

    rules: list[LenientTrainingRunBaselineRule]

    def validate(self, item: LenientTrainingRunBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientTrainingRunBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientTrainingRunBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_training_run_baseline_validator() -> LenientTrainingRunBaselineValidator:
    return LenientTrainingRunBaselineValidator(
        rules=[LenientTrainingRunBaselineLabelLengthRule(max_length=255), LenientTrainingRunBaselineRequiredLabelRule(message="lenient training run baseline needs this field"), LenientTrainingRunBaselineCodePrefixRule(prefix="REF")],
    )


class LenientTrainingRunBaselineStore(Protocol):
    """Keeps lenient training run baselines by code."""

    def find(self, code: str) -> LenientTrainingRunBaseline | None: ...

    def save(self, item: LenientTrainingRunBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientTrainingRunBaseline]: ...


@dataclass
class MemoryLenientTrainingRunBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientTrainingRunBaseline]
    order: list[str]

    def find(self, code: str) -> LenientTrainingRunBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientTrainingRunBaseline) -> None:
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

    def list(self) -> list[LenientTrainingRunBaseline]:
        out: list[LenientTrainingRunBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_training_run_baseline_store() -> LenientTrainingRunBaselineStore:
    return MemoryLenientTrainingRunBaselineStore(items={}, order=[])


@dataclass
class CachedLenientTrainingRunBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientTrainingRunBaselineStore
    entries: dict[str, LenientTrainingRunBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientTrainingRunBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientTrainingRunBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientTrainingRunBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientTrainingRunBaseline]:
        return self.inner.list()


def new_cached_lenient_training_run_baseline_store(
    inner: MemoryLenientTrainingRunBaselineStore,
    ttl: int,
    clock: Clock,
) -> LenientTrainingRunBaselineStore:
    return CachedLenientTrainingRunBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientTrainingRunBaselineQuery:
    """Selects lenient training run baselines. Empty fields match all."""

    channel: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientTrainingRunBaseline) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientTrainingRunBaseline]) -> list[LenientTrainingRunBaseline]:
        matched: list[LenientTrainingRunBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_training_run_baselines(
    store: LenientTrainingRunBaselineStore,
    query: LenientTrainingRunBaselineQuery,
) -> list[LenientTrainingRunBaseline]:
    return query.apply(store.list())


@dataclass
class LenientTrainingRunBaselineView:
    """How screens and exports show a lenient training run baseline."""

    code: str
    label_text: str
    sequence: str
    channel: str
    status_label: str


def to_lenient_training_run_baseline_view(item: LenientTrainingRunBaseline) -> LenientTrainingRunBaselineView:
    return LenientTrainingRunBaselineView(
        code=truncate(item.code, 80),
        label_text=truncate(item.label, 120),
        sequence=str(item.sequence),
        channel=truncate(item.channel, 40),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_training_run_baseline_views(
    items: list[LenientTrainingRunBaseline],
) -> list[LenientTrainingRunBaselineView]:
    views: list[LenientTrainingRunBaselineView] = []
    for item in items:
        views.append(to_lenient_training_run_baseline_view(item))
    return views


def sum_lenient_training_run_baseline_view(view: LenientTrainingRunBaselineView) -> float:
    parsed_sequence = int(view.sequence)
    return float(parsed_sequence)


def classify_lenient_training_run_baseline(score: float) -> str:
    """Names the band a lenient training run baseline score falls in."""
    if score < 14.5:
        return "medium"
    if score < 62.1:
        return "minimal"
    if score < 95.4:
        return "low"
    return "watch"


def probe_lenient_training_run_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-training-run-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_training_run_baseline_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
