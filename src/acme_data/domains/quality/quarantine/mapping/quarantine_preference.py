"""Quarantine preferences: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class QuarantinePreferenceStatus(StrEnum):
    """Where a quarantine preference is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QuarantinePreference:
    """A quarantine preference. Its code is unique within a tenant."""

    code: str
    title: str
    checksum: str
    column: str
    visible: bool
    owner_id: str
    bytes_scanned: int
    channel: str
    accuracy: float
    approved: bool
    status: QuarantinePreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantinePreferenceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QuarantinePreferenceStatus) -> bool:
        match self.status:
            case QuarantinePreferenceStatus.REQUESTED:
                return next_ == QuarantinePreferenceStatus.REVOKED or next_ == QuarantinePreferenceStatus.EXPIRED
            case QuarantinePreferenceStatus.GRANTED:
                return next_ == QuarantinePreferenceStatus.EXPIRED
            case QuarantinePreferenceStatus.REVOKED:
                return next_ == QuarantinePreferenceStatus.EXPIRED
        return False

    def move_to(self, next_: QuarantinePreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_exposure(self) -> float:
        return round(float(self.bytes_scanned) + self.accuracy, 2)

    def copy(self) -> QuarantinePreference:
        return QuarantinePreference(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            column=self.column,
            visible=self.visible,
            owner_id=self.owner_id,
            bytes_scanned=self.bytes_scanned,
            channel=self.channel,
            accuracy=self.accuracy,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_quarantine_preference(code: str, title: str) -> QuarantinePreference:
    """Starts a quarantine preference in status requested."""
    return QuarantinePreference(
        code=code,
        title=title,
        checksum="",
        column="",
        visible=False,
        owner_id="",
        bytes_scanned=0,
        channel="",
        accuracy=0.0,
        approved=False,
        status=QuarantinePreferenceStatus.REQUESTED,
    )


class QuarantinePreferenceRule(Protocol):
    """A rule a quarantine preference must pass. Check returns its problems, or none."""

    def check(self, item: QuarantinePreference) -> list[str]: ...


@dataclass
class QuarantinePreferenceChecksumLengthRule:
    max_length: int

    def check(self, item: QuarantinePreference) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantinePreferenceAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: QuarantinePreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is above maximum"]
        return []


@dataclass
class QuarantinePreferenceRequiredChecksumRule:
    message: str

    def check(self, item: QuarantinePreference) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantinePreferenceVisibleGuardRule:
    limit: int

    def check(self, item: QuarantinePreference) -> list[str]:
        if item.visible and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while visible"]
        return []


@dataclass
class QuarantinePreferenceValidator:
    """Runs every rule of a quarantine preference."""

    rules: list[QuarantinePreferenceRule]

    def validate(self, item: QuarantinePreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantinePreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantinePreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_preference_validator() -> QuarantinePreferenceValidator:
    return QuarantinePreferenceValidator(
        rules=[QuarantinePreferenceChecksumLengthRule(max_length=32), QuarantinePreferenceAllowedOwnerIdRule(allowed=[]), QuarantinePreferenceRequiredChecksumRule(message="quarantine preference needs an entry"), QuarantinePreferenceVisibleGuardRule(limit=64)],
    )


class QuarantinePreferenceStore(Protocol):
    """Keeps quarantine preferences by code."""

    def find(self, code: str) -> QuarantinePreference | None: ...

    def save(self, item: QuarantinePreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantinePreference]: ...


@dataclass
class MemoryQuarantinePreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantinePreference]
    order: list[str]

    def find(self, code: str) -> QuarantinePreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantinePreference) -> None:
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

    def list(self) -> list[QuarantinePreference]:
        out: list[QuarantinePreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_preference_store() -> QuarantinePreferenceStore:
    return MemoryQuarantinePreferenceStore(items={}, order=[])


@dataclass
class CachedQuarantinePreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantinePreferenceStore
    entries: dict[str, QuarantinePreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantinePreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantinePreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantinePreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantinePreference]:
        return self.inner.list()


def new_cached_quarantine_preference_store(
    inner: MemoryQuarantinePreferenceStore,
    ttl: int,
    clock: Clock,
) -> QuarantinePreferenceStore:
    return CachedQuarantinePreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QuarantinePreferenceQuery:
    """Selects quarantine preferences. Empty fields match all."""

    channel: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantinePreference) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantinePreference]) -> list[QuarantinePreference]:
        matched: list[QuarantinePreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_preferences(
    store: QuarantinePreferenceStore,
    query: QuarantinePreferenceQuery,
) -> list[QuarantinePreference]:
    return query.apply(store.list())


class QuarantinePreferenceModifier(Protocol):
    """One step of the quarantine preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantinePreference, value: float) -> float: ...


@dataclass
class QuarantinePreferenceBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: QuarantinePreference, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class CapQuarantinePreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QuarantinePreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelQuarantinePreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: QuarantinePreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentQuarantinePreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QuarantinePreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingQuarantinePreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QuarantinePreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumQuarantinePreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QuarantinePreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QuarantinePreferenceEngine:
    """Runs the quarantine preference steps in order and keeps a trace of each."""

    steps: list[QuarantinePreferenceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: QuarantinePreference) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QuarantinePreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_quarantine_preference_engine() -> QuarantinePreferenceEngine:
    return QuarantinePreferenceEngine(
        steps=[QuarantinePreferenceBytesScannedOffsetAdjuster(weight=0.8), CapQuarantinePreferenceAdjuster(cap=1038.0), ChannelQuarantinePreferenceAdjuster(factors={"south": 0.76, "east": 0.95}), PercentQuarantinePreferenceAdjuster(percent=17.4), RoundingQuarantinePreferenceAdjuster(step=0.1), MinimumQuarantinePreferenceAdjuster(minimum=38.3)],
        trace=[],
        floor=0.4,
        ceiling=27859.2,
    )


@dataclass
class QuarantinePreferenceView:
    """How screens and exports show a quarantine preference."""

    code: str
    title_text: str
    checksum_text: str
    column: str
    visible: str
    owner_id: str
    bytes_scanned: str
    channel_text: str
    accuracy_text: str
    approved: str
    status_label: str


def to_quarantine_preference_view(item: QuarantinePreference) -> QuarantinePreferenceView:
    return QuarantinePreferenceView(
        code=item.code,
        title_text=item.title,
        checksum_text=item.checksum,
        column=item.column,
        visible=f"{item.visible}",
        owner_id=truncate(item.owner_id, 120),
        bytes_scanned=str(item.bytes_scanned),
        channel_text=truncate(item.channel, 40),
        accuracy_text=format(item.accuracy, ".2f"),
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_preference_views(items: list[QuarantinePreference]) -> list[QuarantinePreferenceView]:
    views: list[QuarantinePreferenceView] = []
    for item in items:
        views.append(to_quarantine_preference_view(item))
    return views


def sum_quarantine_preference_view(view: QuarantinePreferenceView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_accuracy = float(view.accuracy_text)
    return float(parsed_bytes_scanned) + parsed_accuracy


def quarantine_preference_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_quarantine_preference_code(code: str) -> str:
    """Puts a quarantine preference code in its canonical QP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QP-"):
        return clean
    return f"QP-{clean.replace(' ', '-')}"
