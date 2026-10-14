"""Primary certification preferences: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryCertificationPreferenceStatus(StrEnum):
    """Where a primary certification preference is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryCertificationPreference:
    """One primary certification preference, with what the planners need to act on it."""

    code: str
    title: str
    grace_days: int
    description: str
    priority: int
    retries: int
    tags: list[str]
    status: PrimaryCertificationPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCertificationPreferenceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCertificationPreferenceStatus) -> bool:
        match self.status:
            case PrimaryCertificationPreferenceStatus.NEW:
                return next_ == PrimaryCertificationPreferenceStatus.DONE
            case PrimaryCertificationPreferenceStatus.QUEUED:
                match next_:
                    case PrimaryCertificationPreferenceStatus.FAILED:
                        return True
                return False
            case PrimaryCertificationPreferenceStatus.RUNNING:
                return next_ == PrimaryCertificationPreferenceStatus.DONE
            case PrimaryCertificationPreferenceStatus.DONE:
                match next_:
                    case PrimaryCertificationPreferenceStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryCertificationPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary certification preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_volume(self) -> float:
        return round(float(self.retries) + float(self.grace_days), 2)

    def copy(self) -> PrimaryCertificationPreference:
        return PrimaryCertificationPreference(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            description=self.description,
            priority=self.priority,
            retries=self.retries,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_certification_preference(code: str, title: str) -> PrimaryCertificationPreference:
    """Starts a primary certification preference in status new."""
    return PrimaryCertificationPreference(
        code=code,
        title=title,
        grace_days=0,
        description="",
        priority=0,
        retries=0,
        tags=[],
        status=PrimaryCertificationPreferenceStatus.NEW,
    )


class PrimaryCertificationPreferenceRule(Protocol):
    """A rule a primary certification preference must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCertificationPreference) -> list[str]: ...


@dataclass
class PrimaryCertificationPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryCertificationPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCertificationPreferenceRequiredDescriptionRule:
    message: str

    def check(self, item: PrimaryCertificationPreference) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCertificationPreferenceAllowedTitleRule:
    allowed: list[str]

    def check(self, item: PrimaryCertificationPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is duplicated"]
        return []


@dataclass
class PrimaryCertificationPreferenceRequiredCodeRule:
    message: str

    def check(self, item: PrimaryCertificationPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCertificationPreferenceTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryCertificationPreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCertificationPreferenceValidator:
    """Runs every rule of a primary certification preference."""

    rules: list[PrimaryCertificationPreferenceRule]

    def validate(self, item: PrimaryCertificationPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryCertificationPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCertificationPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_certification_preference_validator() -> PrimaryCertificationPreferenceValidator:
    return PrimaryCertificationPreferenceValidator(
        rules=[PrimaryCertificationPreferenceCodeLengthRule(max_length=120), PrimaryCertificationPreferenceRequiredDescriptionRule(message="primary certification preference needs an entry"), PrimaryCertificationPreferenceAllowedTitleRule(allowed=["global"]), PrimaryCertificationPreferenceRequiredCodeRule(message="primary certification preference needs a value"), PrimaryCertificationPreferenceTitleLengthRule(max_length=3600)],
    )


class PrimaryCertificationPreferenceStore(Protocol):
    """Keeps primary certification preferences by code."""

    def find(self, code: str) -> PrimaryCertificationPreference | None: ...

    def save(self, item: PrimaryCertificationPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryCertificationPreference]: ...


@dataclass
class MemoryPrimaryCertificationPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryCertificationPreference]
    order: list[str]

    def find(self, code: str) -> PrimaryCertificationPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryCertificationPreference) -> None:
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

    def list(self) -> list[PrimaryCertificationPreference]:
        out: list[PrimaryCertificationPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_certification_preference_store() -> PrimaryCertificationPreferenceStore:
    return MemoryPrimaryCertificationPreferenceStore(items={}, order=[])


@dataclass
class CachedPrimaryCertificationPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryCertificationPreferenceStore
    entries: dict[str, PrimaryCertificationPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryCertificationPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryCertificationPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryCertificationPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryCertificationPreference]:
        return self.inner.list()


def new_cached_primary_certification_preference_store(
    inner: MemoryPrimaryCertificationPreferenceStore,
    ttl: int,
    clock: Clock,
) -> PrimaryCertificationPreferenceStore:
    return CachedPrimaryCertificationPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryCertificationPreferenceQuery:
    """Selects primary certification preferences. Empty fields match all."""

    title: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryCertificationPreference) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryCertificationPreference]) -> list[PrimaryCertificationPreference]:
        matched: list[PrimaryCertificationPreference] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_certification_preferences(
    store: PrimaryCertificationPreferenceStore,
    query: PrimaryCertificationPreferenceQuery,
) -> list[PrimaryCertificationPreference]:
    return query.apply(store.list())


class PrimaryCertificationPreferenceModifier(Protocol):
    """One step of the primary certification preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryCertificationPreference, value: float) -> float: ...


@dataclass
class PercentPrimaryCertificationPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryCertificationPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryCertificationPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryCertificationPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitlePrimaryCertificationPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PrimaryCertificationPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryCertificationPreferenceEngine:
    """Runs the primary certification preference steps in order and keeps a trace of each."""

    steps: list[PrimaryCertificationPreferenceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryCertificationPreference) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[PrimaryCertificationPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_certification_preference_engine() -> PrimaryCertificationPreferenceEngine:
    return PrimaryCertificationPreferenceEngine(
        steps=[PercentPrimaryCertificationPreferenceAdjuster(percent=14.5), RoundingPrimaryCertificationPreferenceAdjuster(step=5.0), TitlePrimaryCertificationPreferenceAdjuster(factors={"south": 1.27})],
        trace=[],
        floor=3.0,
        ceiling=92306.8,
    )


@dataclass
class PrimaryCertificationPreferenceView:
    """How screens and exports show a primary certification preference."""

    code: str
    title_text: str
    grace_days_text: str
    description_text: str
    priority: str
    retries_text: str
    status_label: str


def to_primary_certification_preference_view(
    item: PrimaryCertificationPreference,
) -> PrimaryCertificationPreferenceView:
    return PrimaryCertificationPreferenceView(
        code=item.code,
        title_text=item.title,
        grace_days_text=str(item.grace_days),
        description_text=item.description,
        priority=str(item.priority),
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_primary_certification_preference_views(
    items: list[PrimaryCertificationPreference],
) -> list[PrimaryCertificationPreferenceView]:
    views: list[PrimaryCertificationPreferenceView] = []
    for item in items:
        views.append(to_primary_certification_preference_view(item))
    return views


def sum_primary_certification_preference_view(view: PrimaryCertificationPreferenceView) -> float:
    parsed_grace_days = int(view.grace_days_text)
    parsed_priority = int(view.priority)
    parsed_retries = int(view.retries_text)
    return float(parsed_grace_days) + float(parsed_priority) + float(parsed_retries)


@dataclass
class PrimaryCertificationPreferenceService:
    """Moves primary certification preferences through their life cycle and keeps a journal of what it did."""

    store: PrimaryCertificationPreferenceStore
    validator: PrimaryCertificationPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryCertificationPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary certification preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryCertificationPreferenceStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary certification preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryCertificationPreferenceStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary certification preference {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_primary_certification_preference_service(
    store: PrimaryCertificationPreferenceStore,
    clock: Clock,
) -> PrimaryCertificationPreferenceService:
    return PrimaryCertificationPreferenceService(
        store=store,
        validator=default_primary_certification_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_certification_preference_engine(),
    )


def merge_primary_certification_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_primary_certification_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-certification-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_certification_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
