"""Manual measure drafts: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualMeasureDraftStatus(StrEnum):
    """Where a manual measure draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualMeasureDraft:
    """One manual measure draft, with what the planners need to act on it."""

    code: str
    label: str
    notes: str
    version: int
    attributes: dict[str, str]
    updated_at: int
    status: ManualMeasureDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualMeasureDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualMeasureDraftStatus) -> bool:
        match self.status:
            case ManualMeasureDraftStatus.OPEN:
                return next_ == ManualMeasureDraftStatus.IN_REVIEW
            case ManualMeasureDraftStatus.IN_REVIEW:
                match next_:
                    case ManualMeasureDraftStatus.RESOLVED:
                        return True
                return False
            case ManualMeasureDraftStatus.RESOLVED:
                return next_ == ManualMeasureDraftStatus.ARCHIVED
            case ManualMeasureDraftStatus.REOPENED:
                return next_ == ManualMeasureDraftStatus.ARCHIVED
        return False

    def move_to(self, next_: ManualMeasureDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual measure draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(float(self.updated_at) * float(self.version), 2)

    def copy(self) -> ManualMeasureDraft:
        return ManualMeasureDraft(
            code=self.code,
            label=self.label,
            notes=self.notes,
            version=self.version,
            attributes=self.attributes,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_measure_draft(code: str, label: str) -> ManualMeasureDraft:
    """Starts a manual measure draft in status open."""
    return ManualMeasureDraft(
        code=code,
        label=label,
        notes="",
        version=0,
        attributes={},
        updated_at=0,
        status=ManualMeasureDraftStatus.OPEN,
    )


class ManualMeasureDraftRule(Protocol):
    """A rule a manual measure draft must pass. Check returns its problems, or none."""

    def check(self, item: ManualMeasureDraft) -> list[str]: ...


@dataclass
class ManualMeasureDraftVersionRangeRule:
    min: int
    max: int

    def check(self, item: ManualMeasureDraft) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualMeasureDraftAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ManualMeasureDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is inconsistent"]
        return []


@dataclass
class ManualMeasureDraftNotesLengthRule:
    max_length: int

    def check(self, item: ManualMeasureDraft) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualMeasureDraftCodeLengthRule:
    max_length: int

    def check(self, item: ManualMeasureDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualMeasureDraftRequiredNotesRule:
    message: str

    def check(self, item: ManualMeasureDraft) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualMeasureDraftCodePrefixRule:
    prefix: str

    def check(self, item: ManualMeasureDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualMeasureDraftValidator:
    """Runs every rule of a manual measure draft."""

    rules: list[ManualMeasureDraftRule]

    def validate(self, item: ManualMeasureDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualMeasureDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualMeasureDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_measure_draft_validator() -> ManualMeasureDraftValidator:
    return ManualMeasureDraftValidator(
        rules=[ManualMeasureDraftVersionRangeRule(min=80, max=3600), ManualMeasureDraftAllowedLabelRule(allowed=["scheduled", "weighted"]), ManualMeasureDraftNotesLengthRule(max_length=86400), ManualMeasureDraftCodeLengthRule(max_length=255), ManualMeasureDraftRequiredNotesRule(message="manual measure draft needs a value"), ManualMeasureDraftCodePrefixRule(prefix="X")],
    )


class ManualMeasureDraftStore(Protocol):
    """Keeps manual measure drafts by code."""

    def find(self, code: str) -> ManualMeasureDraft | None: ...

    def save(self, item: ManualMeasureDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualMeasureDraft]: ...


@dataclass
class MemoryManualMeasureDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualMeasureDraft]
    order: list[str]

    def find(self, code: str) -> ManualMeasureDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualMeasureDraft) -> None:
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

    def list(self) -> list[ManualMeasureDraft]:
        out: list[ManualMeasureDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_measure_draft_store() -> ManualMeasureDraftStore:
    return MemoryManualMeasureDraftStore(items={}, order=[])


@dataclass
class CachedManualMeasureDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualMeasureDraftStore
    entries: dict[str, ManualMeasureDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualMeasureDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualMeasureDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualMeasureDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualMeasureDraft]:
        return self.inner.list()


def new_cached_manual_measure_draft_store(
    inner: MemoryManualMeasureDraftStore,
    ttl: int,
    clock: Clock,
) -> ManualMeasureDraftStore:
    return CachedManualMeasureDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualMeasureDraftQuery:
    """Selects manual measure drafts. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualMeasureDraft) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualMeasureDraft]) -> list[ManualMeasureDraft]:
        matched: list[ManualMeasureDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_measure_drafts(
    store: ManualMeasureDraftStore,
    query: ManualMeasureDraftQuery,
) -> list[ManualMeasureDraft]:
    return query.apply(store.list())


class ManualMeasureDraftAdjuster(Protocol):
    """One step of the manual measure draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualMeasureDraft, value: float) -> float: ...


@dataclass
class LabelManualMeasureDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ManualMeasureDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapManualMeasureDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualMeasureDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentManualMeasureDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualMeasureDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualMeasureDraftEngine:
    """Runs the manual measure draft steps in order and keeps a trace of each."""

    steps: list[ManualMeasureDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualMeasureDraft) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualMeasureDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_measure_draft_engine() -> ManualMeasureDraftEngine:
    return ManualMeasureDraftEngine(
        steps=[LabelManualMeasureDraftAdjuster(factors={"south": 0.92, "central": 0.82}), CapManualMeasureDraftAdjuster(cap=6111.0), PercentManualMeasureDraftAdjuster(percent=18.3)],
        trace=[],
        floor=3.8,
        ceiling=90577.7,
    )


@dataclass
class ManualMeasureDraftService:
    """Moves manual measure drafts through their life cycle and keeps a journal of what it did."""

    store: ManualMeasureDraftStore
    validator: ManualMeasureDraftValidator
    clock: Clock
    journal: list[str]
    engine: ManualMeasureDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual measure draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualMeasureDraftStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual measure draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualMeasureDraftStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual measure draft {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_measure_draft_service(store: ManualMeasureDraftStore, clock: Clock) -> ManualMeasureDraftService:
    return ManualMeasureDraftService(
        store=store,
        validator=default_manual_measure_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_measure_draft_engine(),
    )


def normalize_manual_measure_draft_code(code: str) -> str:
    """Puts a manual measure draft code in its canonical MMD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MMD-"):
        return clean
    return f"MMD-{clean.replace(' ', '-')}"


def classify_manual_measure_draft(score: float) -> str:
    """Names the band a manual measure draft score falls in."""
    if score < 26.4:
        return "ok"
    if score < 37.9:
        return "elevated"
    if score < 75.5:
        return "high"
    if score < 87.8:
        return "low"
    return "critical"


def probe_manual_measure_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-measure-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
