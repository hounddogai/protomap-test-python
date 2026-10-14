"""Manual access request preferences: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ManualAccessRequestPreferenceStatus(StrEnum):
    """Where a manual access request preference is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualAccessRequestPreference:
    """A manual access request preference. Its code is unique within a tenant."""

    code: str
    label: str
    bytes_scanned: int
    accuracy: float
    sequence: int
    watermark: int
    description: str
    retries: int
    status: ManualAccessRequestPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualAccessRequestPreferenceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualAccessRequestPreferenceStatus) -> bool:
        match self.status:
            case ManualAccessRequestPreferenceStatus.REQUESTED:
                return next_ == ManualAccessRequestPreferenceStatus.REVOKED or next_ == ManualAccessRequestPreferenceStatus.EXPIRED
            case ManualAccessRequestPreferenceStatus.GRANTED:
                match next_:
                    case ManualAccessRequestPreferenceStatus.REVOKED | ManualAccessRequestPreferenceStatus.EXPIRED:
                        return True
                return False
            case ManualAccessRequestPreferenceStatus.REVOKED:
                return next_ == ManualAccessRequestPreferenceStatus.EXPIRED
        return False

    def move_to(self, next_: ManualAccessRequestPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual access request preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'manual access request preference'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.accuracy - float(self.watermark), 2)

    def copy(self) -> ManualAccessRequestPreference:
        return ManualAccessRequestPreference(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            accuracy=self.accuracy,
            sequence=self.sequence,
            watermark=self.watermark,
            description=self.description,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_access_request_preference(code: str, label: str) -> ManualAccessRequestPreference:
    """Starts a manual access request preference in status requested."""
    return ManualAccessRequestPreference(
        code=code,
        label=label,
        bytes_scanned=0,
        accuracy=0.0,
        sequence=0,
        watermark=0,
        description="",
        retries=0,
        status=ManualAccessRequestPreferenceStatus.REQUESTED,
    )


class ManualAccessRequestPreferenceRule(Protocol):
    """A rule a manual access request preference must pass. Check returns its problems, or none."""

    def check(self, item: ManualAccessRequestPreference) -> list[str]: ...


@dataclass
class ManualAccessRequestPreferenceRequiredLabelRule:
    message: str

    def check(self, item: ManualAccessRequestPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualAccessRequestPreferenceSequenceRangeRule:
    min: int
    max: int

    def check(self, item: ManualAccessRequestPreference) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualAccessRequestPreferenceRequiredDescriptionRule:
    message: str

    def check(self, item: ManualAccessRequestPreference) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualAccessRequestPreferenceValidator:
    """Runs every rule of a manual access request preference."""

    rules: list[ManualAccessRequestPreferenceRule]

    def validate(self, item: ManualAccessRequestPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualAccessRequestPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualAccessRequestPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_access_request_preference_validator() -> ManualAccessRequestPreferenceValidator:
    return ManualAccessRequestPreferenceValidator(
        rules=[ManualAccessRequestPreferenceRequiredLabelRule(message="manual access request preference needs an entry"), ManualAccessRequestPreferenceSequenceRangeRule(min=3600, max=86400), ManualAccessRequestPreferenceRequiredDescriptionRule(message="manual access request preference needs an entry")],
    )


class ManualAccessRequestPreferenceStore(Protocol):
    """Keeps manual access request preferences by code."""

    def find(self, code: str) -> ManualAccessRequestPreference | None: ...

    def save(self, item: ManualAccessRequestPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualAccessRequestPreference]: ...


@dataclass
class MemoryManualAccessRequestPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualAccessRequestPreference]
    order: list[str]

    def find(self, code: str) -> ManualAccessRequestPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualAccessRequestPreference) -> None:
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

    def list(self) -> list[ManualAccessRequestPreference]:
        out: list[ManualAccessRequestPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_access_request_preference_store() -> ManualAccessRequestPreferenceStore:
    return MemoryManualAccessRequestPreferenceStore(items={}, order=[])


@dataclass
class CachedManualAccessRequestPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualAccessRequestPreferenceStore
    entries: dict[str, ManualAccessRequestPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualAccessRequestPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualAccessRequestPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualAccessRequestPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualAccessRequestPreference]:
        return self.inner.list()


def new_cached_manual_access_request_preference_store(
    inner: MemoryManualAccessRequestPreferenceStore,
    ttl: int,
    clock: Clock,
) -> ManualAccessRequestPreferenceStore:
    return CachedManualAccessRequestPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualAccessRequestPreferenceQuery:
    """Selects manual access request preferences. Empty fields match all."""

    label: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualAccessRequestPreference) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualAccessRequestPreference]) -> list[ManualAccessRequestPreference]:
        matched: list[ManualAccessRequestPreference] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_access_request_preferences(
    store: ManualAccessRequestPreferenceStore,
    query: ManualAccessRequestPreferenceQuery,
) -> list[ManualAccessRequestPreference]:
    return query.apply(store.list())


class ManualAccessRequestPreferenceStep(Protocol):
    """One step of the manual access request preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualAccessRequestPreference, value: float) -> float: ...


@dataclass
class PercentManualAccessRequestPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualAccessRequestPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualAccessRequestPreferenceSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: ManualAccessRequestPreference, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class RoundingManualAccessRequestPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualAccessRequestPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumManualAccessRequestPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualAccessRequestPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualAccessRequestPreferenceEngine:
    """Runs the manual access request preference steps in order and keeps a trace of each."""

    steps: list[ManualAccessRequestPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualAccessRequestPreference) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualAccessRequestPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_access_request_preference_engine() -> ManualAccessRequestPreferenceEngine:
    return ManualAccessRequestPreferenceEngine(
        steps=[PercentManualAccessRequestPreferenceAdjuster(percent=-23.8), ManualAccessRequestPreferenceSequenceOffsetAdjuster(weight=0.42), RoundingManualAccessRequestPreferenceAdjuster(step=1.0), MinimumManualAccessRequestPreferenceAdjuster(minimum=11.1)],
        trace=[],
        floor=0.8,
        ceiling=72381.1,
    )


@dataclass
class ManualAccessRequestPreferenceView:
    """How screens and exports show a manual access request preference."""

    code: str
    label: str
    bytes_scanned: str
    accuracy_text: str
    sequence: str
    watermark: str
    description: str
    retries_text: str
    status_label: str


def to_manual_access_request_preference_view(
    item: ManualAccessRequestPreference,
) -> ManualAccessRequestPreferenceView:
    return ManualAccessRequestPreferenceView(
        code=item.code,
        label=truncate(item.label, 120),
        bytes_scanned=str(item.bytes_scanned),
        accuracy_text=format(item.accuracy, ".2f"),
        sequence=str(item.sequence),
        watermark=str(item.watermark),
        description=truncate(item.description, 120),
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_manual_access_request_preference_views(
    items: list[ManualAccessRequestPreference],
) -> list[ManualAccessRequestPreferenceView]:
    views: list[ManualAccessRequestPreferenceView] = []
    for item in items:
        views.append(to_manual_access_request_preference_view(item))
    return views


def sum_manual_access_request_preference_view(view: ManualAccessRequestPreferenceView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_accuracy = float(view.accuracy_text)
    parsed_sequence = int(view.sequence)
    return float(parsed_bytes_scanned) + parsed_accuracy + float(parsed_sequence)


def manual_access_request_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def probe_manual_access_request_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-access-request-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
