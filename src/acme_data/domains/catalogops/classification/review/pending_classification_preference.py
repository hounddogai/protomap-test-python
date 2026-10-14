"""Pending classification preferences: the record, its validation rules, stores, calculation, views, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.digest.adaptive_glossary_term_score import AdaptiveGlossaryTermScore
from acme_data.domains.catalogops.glossary_term.digest.manual_glossary_term_slot import (
    manual_glossary_term_slot_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingClassificationPreferenceStatus(StrEnum):
    """Where a pending classification preference is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingClassificationPreference:
    """A pending classification preference. Its code is unique within a tenant."""

    code: str
    name: str
    schema_version: int
    retries: int
    margin: float
    reviewer: str
    ends_at: int
    discount: float
    floor_value: float
    priority: int
    expires_at: int
    status: PendingClassificationPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingClassificationPreferenceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingClassificationPreferenceStatus) -> bool:
        match self.status:
            case PendingClassificationPreferenceStatus.REQUESTED:
                match next_:
                    case PendingClassificationPreferenceStatus.GRANTED | PendingClassificationPreferenceStatus.REVOKED:
                        return True
                return False
            case PendingClassificationPreferenceStatus.GRANTED:
                return next_ == PendingClassificationPreferenceStatus.REVOKED or next_ == PendingClassificationPreferenceStatus.EXPIRED
            case PendingClassificationPreferenceStatus.REVOKED:
                match next_:
                    case PendingClassificationPreferenceStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingClassificationPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending classification preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_load(self) -> float:
        return round(float(self.retries) * self.margin, 2)

    def copy(self) -> PendingClassificationPreference:
        return PendingClassificationPreference(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            retries=self.retries,
            margin=self.margin,
            reviewer=self.reviewer,
            ends_at=self.ends_at,
            discount=self.discount,
            floor_value=self.floor_value,
            priority=self.priority,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_classification_preference(code: str, name: str) -> PendingClassificationPreference:
    """Starts a pending classification preference in status requested."""
    return PendingClassificationPreference(
        code=code,
        name=name,
        schema_version=0,
        retries=0,
        margin=0.0,
        reviewer="",
        ends_at=0,
        discount=0.0,
        floor_value=0.0,
        priority=0,
        expires_at=0,
        status=PendingClassificationPreferenceStatus.REQUESTED,
    )


class PendingClassificationPreferenceRule(Protocol):
    """A rule a pending classification preference must pass. Check returns its problems, or none."""

    def check(self, item: PendingClassificationPreference) -> list[str]: ...


@dataclass
class PendingClassificationPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: PendingClassificationPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingClassificationPreferenceReviewerLengthRule:
    max_length: int

    def check(self, item: PendingClassificationPreference) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingClassificationPreferenceNameLengthRule:
    max_length: int

    def check(self, item: PendingClassificationPreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingClassificationPreferenceRequiredNameRule:
    message: str

    def check(self, item: PendingClassificationPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingClassificationPreferenceValidator:
    """Runs every rule of a pending classification preference."""

    rules: list[PendingClassificationPreferenceRule]

    def validate(self, item: PendingClassificationPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingClassificationPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingClassificationPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_classification_preference_validator() -> PendingClassificationPreferenceValidator:
    return PendingClassificationPreferenceValidator(
        rules=[PendingClassificationPreferenceCodeLengthRule(max_length=16), PendingClassificationPreferenceReviewerLengthRule(max_length=16), PendingClassificationPreferenceNameLengthRule(max_length=86400), PendingClassificationPreferenceRequiredNameRule(message="pending classification preference needs an entry")],
    )


class PendingClassificationPreferenceStore(Protocol):
    """Keeps pending classification preferences by code."""

    def find(self, code: str) -> PendingClassificationPreference | None: ...

    def save(self, item: PendingClassificationPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingClassificationPreference]: ...


@dataclass
class MemoryPendingClassificationPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingClassificationPreference]
    order: list[str]

    def find(self, code: str) -> PendingClassificationPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingClassificationPreference) -> None:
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

    def list(self) -> list[PendingClassificationPreference]:
        out: list[PendingClassificationPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_classification_preference_store() -> PendingClassificationPreferenceStore:
    return MemoryPendingClassificationPreferenceStore(items={}, order=[])


@dataclass
class CachedPendingClassificationPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingClassificationPreferenceStore
    entries: dict[str, PendingClassificationPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingClassificationPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingClassificationPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingClassificationPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingClassificationPreference]:
        return self.inner.list()


def new_cached_pending_classification_preference_store(
    inner: MemoryPendingClassificationPreferenceStore,
    ttl: int,
    clock: Clock,
) -> PendingClassificationPreferenceStore:
    return CachedPendingClassificationPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingClassificationPreferenceQuery:
    """Selects pending classification preferences. Empty fields match all."""

    name: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingClassificationPreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingClassificationPreference]) -> list[PendingClassificationPreference]:
        matched: list[PendingClassificationPreference] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_classification_preferences(
    store: PendingClassificationPreferenceStore,
    query: PendingClassificationPreferenceQuery,
) -> list[PendingClassificationPreference]:
    return query.apply(store.list())


class PendingClassificationPreferenceStep(Protocol):
    """One step of the pending classification preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingClassificationPreference, value: float) -> float: ...


@dataclass
class PercentPendingClassificationPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingClassificationPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPendingClassificationPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingClassificationPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPendingClassificationPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingClassificationPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingClassificationPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingClassificationPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPendingClassificationPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingClassificationPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingClassificationPreferenceRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: PendingClassificationPreference, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class PendingClassificationPreferenceEngine:
    """Runs the pending classification preference steps in order and keeps a trace of each."""

    steps: list[PendingClassificationPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingClassificationPreference) -> float:
        current = item.effective_load()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingClassificationPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_classification_preference_engine(flags: Registry) -> PendingClassificationPreferenceEngine:
    return PendingClassificationPreferenceEngine(
        steps=[PercentPendingClassificationPreferenceAdjuster(percent=5.9), CapPendingClassificationPreferenceAdjuster(cap=19982.0), FlaggedPendingClassificationPreferenceAdjuster(flags=flags, flag="pending-classification-preference-primary", percent=-2.6), TieredPendingClassificationPreferenceAdjuster(bounds=[865.0, 2127.0, 4553.0], rates=[0.87, 1.05, 1.01]), RoundingPendingClassificationPreferenceAdjuster(step=5.0), PendingClassificationPreferenceRetriesOffsetAdjuster(weight=1.79)],
        trace=[],
        floor=1.4,
        ceiling=16169.2,
    )


@dataclass
class PendingClassificationPreferenceView:
    """How screens and exports show a pending classification preference."""

    code_text: str
    name: str
    schema_version_text: str
    retries_text: str
    margin: str
    reviewer_text: str
    ends_at: str
    discount: str
    floor_value_text: str
    priority: str
    expires_at_text: str
    status_label: str


def to_pending_classification_preference_view(
    item: PendingClassificationPreference,
) -> PendingClassificationPreferenceView:
    return PendingClassificationPreferenceView(
        code_text=truncate(item.code, 80),
        name=truncate(item.name, 40),
        schema_version_text=str(item.schema_version),
        retries_text=str(item.retries),
        margin=format(item.margin, ".2f"),
        reviewer_text=item.reviewer,
        ends_at=str(item.ends_at),
        discount=format(item.discount, ".2f"),
        floor_value_text=format(item.floor_value, ".2f"),
        priority=str(item.priority),
        expires_at_text=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_pending_classification_preference_views(
    items: list[PendingClassificationPreference],
) -> list[PendingClassificationPreferenceView]:
    views: list[PendingClassificationPreferenceView] = []
    for item in items:
        views.append(to_pending_classification_preference_view(item))
    return views


def sum_pending_classification_preference_view(view: PendingClassificationPreferenceView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    parsed_retries = int(view.retries_text)
    parsed_margin = float(view.margin)
    return float(parsed_schema_version) + float(parsed_retries) + parsed_margin


@dataclass
class PendingClassificationPreferenceCoordinator:
    """Moves pending classification preferences through their life cycle and keeps a journal of what it did."""

    store: PendingClassificationPreferenceStore
    validator: PendingClassificationPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: PendingClassificationPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending classification preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingClassificationPreferenceStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending classification preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingClassificationPreferenceStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending classification preference {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_classification_preference_coordinator(
    store: PendingClassificationPreferenceStore,
    clock: Clock,
    flags: Registry,
) -> PendingClassificationPreferenceCoordinator:
    return PendingClassificationPreferenceCoordinator(
        store=store,
        validator=default_pending_classification_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_classification_preference_engine(flags),
    )


def normalize_pending_classification_preference_code(code: str) -> str:
    """Puts a pending classification preference code in its canonical PCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCP-"):
        return clean
    return f"PCP-{clean.replace(' ', '-')}"


def probe_pending_classification_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-classification-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_adaptive_glossary_term_scores_for_preference(
    items: list[AdaptiveGlossaryTermScore],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_pending_classification_preferences_from_score(
    items: list[AdaptiveGlossaryTermScore],
) -> list[PendingClassificationPreference]:
    out: list[PendingClassificationPreference] = []
    for item in items:
        derived = new_pending_classification_preference(item.code + "-draft", item.label())
        out.append(derived)
    return out


def reconcile_pending_classification_preference(item: PendingClassificationPreference) -> float:
    return manual_glossary_term_slot_weight(1, True)
