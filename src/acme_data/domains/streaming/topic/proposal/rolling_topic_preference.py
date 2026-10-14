"""Rolling topic preferences: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingTopicPreferenceStatus(StrEnum):
    """Where a rolling topic preference is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingTopicPreference:
    """A rolling topic preference as the topic team keeps it."""

    code: str
    label: str
    watermark: int
    version: int
    unit: str
    status: RollingTopicPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingTopicPreferenceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingTopicPreferenceStatus) -> bool:
        match self.status:
            case RollingTopicPreferenceStatus.PLANNED:
                match next_:
                    case RollingTopicPreferenceStatus.CANCELLED:
                        return True
                return False
            case RollingTopicPreferenceStatus.SCHEDULED:
                return next_ == RollingTopicPreferenceStatus.IN_PROGRESS or next_ == RollingTopicPreferenceStatus.COMPLETED
            case RollingTopicPreferenceStatus.IN_PROGRESS:
                return next_ == RollingTopicPreferenceStatus.COMPLETED
            case RollingTopicPreferenceStatus.COMPLETED:
                return next_ == RollingTopicPreferenceStatus.CANCELLED
        return False

    def move_to(self, next_: RollingTopicPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling topic preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_volume(self) -> float:
        return round(float(self.watermark) + float(self.version), 2)

    def copy(self) -> RollingTopicPreference:
        return RollingTopicPreference(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            version=self.version,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_rolling_topic_preference(code: str, label: str) -> RollingTopicPreference:
    """Starts a rolling topic preference in status planned."""
    return RollingTopicPreference(
        code=code,
        label=label,
        watermark=0,
        version=0,
        unit="",
        status=RollingTopicPreferenceStatus.PLANNED,
    )


class RollingTopicPreferenceRule(Protocol):
    """A rule a rolling topic preference must pass. Check returns its problems, or none."""

    def check(self, item: RollingTopicPreference) -> list[str]: ...


@dataclass
class RollingTopicPreferenceWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: RollingTopicPreference) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingTopicPreferenceRequiredLabelRule:
    message: str

    def check(self, item: RollingTopicPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingTopicPreferenceRequiredCodeRule:
    message: str

    def check(self, item: RollingTopicPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingTopicPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: RollingTopicPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingTopicPreferenceLabelLengthRule:
    max_length: int

    def check(self, item: RollingTopicPreference) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingTopicPreferenceValidator:
    """Runs every rule of a rolling topic preference."""

    rules: list[RollingTopicPreferenceRule]

    def validate(self, item: RollingTopicPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingTopicPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingTopicPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_topic_preference_validator() -> RollingTopicPreferenceValidator:
    return RollingTopicPreferenceValidator(
        rules=[RollingTopicPreferenceWatermarkRangeRule(min=3600, max=86400), RollingTopicPreferenceRequiredLabelRule(message="rolling topic preference needs an entry"), RollingTopicPreferenceRequiredCodeRule(message="rolling topic preference needs a value"), RollingTopicPreferenceCodeLengthRule(max_length=86400), RollingTopicPreferenceLabelLengthRule(max_length=255)],
    )


class RollingTopicPreferenceStore(Protocol):
    """Keeps rolling topic preferences by code."""

    def find(self, code: str) -> RollingTopicPreference | None: ...

    def save(self, item: RollingTopicPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingTopicPreference]: ...


@dataclass
class MemoryRollingTopicPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingTopicPreference]
    order: list[str]

    def find(self, code: str) -> RollingTopicPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingTopicPreference) -> None:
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

    def list(self) -> list[RollingTopicPreference]:
        out: list[RollingTopicPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_topic_preference_store() -> RollingTopicPreferenceStore:
    return MemoryRollingTopicPreferenceStore(items={}, order=[])


@dataclass
class CachedRollingTopicPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingTopicPreferenceStore
    entries: dict[str, RollingTopicPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingTopicPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingTopicPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingTopicPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingTopicPreference]:
        return self.inner.list()


def new_cached_rolling_topic_preference_store(
    inner: MemoryRollingTopicPreferenceStore,
    ttl: int,
    clock: Clock,
) -> RollingTopicPreferenceStore:
    return CachedRollingTopicPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingTopicPreferenceQuery:
    """Selects rolling topic preferences. Empty fields match all."""

    unit: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingTopicPreference) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingTopicPreference]) -> list[RollingTopicPreference]:
        matched: list[RollingTopicPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_topic_preferences(
    store: RollingTopicPreferenceStore,
    query: RollingTopicPreferenceQuery,
) -> list[RollingTopicPreference]:
    return query.apply(store.list())


@dataclass
class RollingTopicPreferenceReport:
    """Totals of rolling topic preferences by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_rolling_topic_preference_report(
    title: str,
    items: list[RollingTopicPreference],
    clock: Clock,
) -> RollingTopicPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return RollingTopicPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_topic_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26319.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26319.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_rolling_topic_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-topic-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_rolling_topic_preference_code(code: str) -> str:
    """Puts a rolling topic preference code in its canonical RTP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RTP-"):
        return clean
    return f"RTP-{clean.replace(' ', '-')}"


def rolling_topic_preference_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
