"""Classification drafts: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ClassificationDraftStatus(StrEnum):
    """Where a classification draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ClassificationDraft:
    """A classification draft as the classification team keeps it."""

    code: str
    name: str
    owner_team: str
    cost: float
    attempts: int
    locale: str
    label: str
    reviewer: str
    created_at: int
    minimum: float
    status: ClassificationDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ClassificationDraftStatus) -> bool:
        match self.status:
            case ClassificationDraftStatus.NEW:
                return next_ == ClassificationDraftStatus.RUNNING
            case ClassificationDraftStatus.QUEUED:
                return next_ == ClassificationDraftStatus.DONE or next_ == ClassificationDraftStatus.FAILED
            case ClassificationDraftStatus.RUNNING:
                match next_:
                    case ClassificationDraftStatus.DONE | ClassificationDraftStatus.FAILED:
                        return True
                return False
            case ClassificationDraftStatus.DONE:
                return next_ == ClassificationDraftStatus.FAILED
        return False

    def move_to(self, next_: ClassificationDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_value(self) -> float:
        return round(float(self.attempts) * float(self.created_at), 2)

    def copy(self) -> ClassificationDraft:
        return ClassificationDraft(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            cost=self.cost,
            attempts=self.attempts,
            locale=self.locale,
            label=self.label,
            reviewer=self.reviewer,
            created_at=self.created_at,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_classification_draft(code: str, name: str) -> ClassificationDraft:
    """Starts a classification draft in status new."""
    return ClassificationDraft(
        code=code,
        name=name,
        owner_team="",
        cost=0.0,
        attempts=0,
        locale="",
        label="",
        reviewer="",
        created_at=0,
        minimum=0.0,
        status=ClassificationDraftStatus.NEW,
    )


class ClassificationDraftRule(Protocol):
    """A rule a classification draft must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationDraft) -> list[str]: ...


@dataclass
class ClassificationDraftRequiredNameRule:
    message: str

    def check(self, item: ClassificationDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationDraftNameLengthRule:
    max_length: int

    def check(self, item: ClassificationDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationDraftRequiredCodeRule:
    message: str

    def check(self, item: ClassificationDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationDraftValidator:
    """Runs every rule of a classification draft."""

    rules: list[ClassificationDraftRule]

    def validate(self, item: ClassificationDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ClassificationDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_draft_validator() -> ClassificationDraftValidator:
    return ClassificationDraftValidator(
        rules=[ClassificationDraftRequiredNameRule(message="classification draft needs this field"), ClassificationDraftNameLengthRule(max_length=1000), ClassificationDraftRequiredCodeRule(message="classification draft needs a value")],
    )


class ClassificationDraftStore(Protocol):
    """Keeps classification drafts by code."""

    def find(self, code: str) -> ClassificationDraft | None: ...

    def save(self, item: ClassificationDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationDraft]: ...


@dataclass
class MemoryClassificationDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationDraft]
    order: list[str]

    def find(self, code: str) -> ClassificationDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationDraft) -> None:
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

    def list(self) -> list[ClassificationDraft]:
        out: list[ClassificationDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_draft_store() -> ClassificationDraftStore:
    return MemoryClassificationDraftStore(items={}, order=[])


@dataclass
class CachedClassificationDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationDraftStore
    entries: dict[str, ClassificationDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationDraft]:
        return self.inner.list()


def new_cached_classification_draft_store(
    inner: MemoryClassificationDraftStore,
    ttl: int,
    clock: Clock,
) -> ClassificationDraftStore:
    return CachedClassificationDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationDraftQuery:
    """Selects classification drafts. Empty fields match all."""

    owner_team: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationDraft) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationDraft]) -> list[ClassificationDraft]:
        matched: list[ClassificationDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_drafts(
    store: ClassificationDraftStore,
    query: ClassificationDraftQuery,
) -> list[ClassificationDraft]:
    return query.apply(store.list())


class ClassificationDraftFactor(Protocol):
    """One step of the classification draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationDraft, value: float) -> float: ...


@dataclass
class ClassificationDraftAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: ClassificationDraft, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class OwnerTeamClassificationDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ClassificationDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapClassificationDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ClassificationDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedClassificationDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ClassificationDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingClassificationDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ClassificationDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumClassificationDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ClassificationDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ClassificationDraftEngine:
    """Runs the classification draft steps in order and keeps a trace of each."""

    steps: list[ClassificationDraftFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ClassificationDraft) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ClassificationDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_classification_draft_engine(flags: Registry) -> ClassificationDraftEngine:
    return ClassificationDraftEngine(
        steps=[ClassificationDraftAttemptsOffsetAdjuster(weight=1.55), OwnerTeamClassificationDraftAdjuster(factors={"east": 1.02, "online": 1.08, "central": 1.08}), CapClassificationDraftAdjuster(cap=28403.0), FlaggedClassificationDraftAdjuster(flags=flags, flag="classification-draft-regional", percent=9.7), RoundingClassificationDraftAdjuster(step=5.0), MinimumClassificationDraftAdjuster(minimum=12.9)],
        trace=[],
        floor=2.9,
        ceiling=94146.0,
    )


@dataclass
class ClassificationDraftView:
    """How screens and exports show a classification draft."""

    code: str
    name: str
    owner_team: str
    cost: str
    attempts_text: str
    locale: str
    label: str
    reviewer_text: str
    created_at: str
    minimum_text: str
    status_label: str


def to_classification_draft_view(item: ClassificationDraft) -> ClassificationDraftView:
    return ClassificationDraftView(
        code=item.code,
        name=truncate(item.name, 80),
        owner_team=item.owner_team,
        cost=format(item.cost, ".2f"),
        attempts_text=str(item.attempts),
        locale=item.locale,
        label=truncate(item.label, 64),
        reviewer_text=item.reviewer,
        created_at=str(item.created_at),
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_classification_draft_views(items: list[ClassificationDraft]) -> list[ClassificationDraftView]:
    views: list[ClassificationDraftView] = []
    for item in items:
        views.append(to_classification_draft_view(item))
    return views


def sum_classification_draft_view(view: ClassificationDraftView) -> float:
    parsed_cost = float(view.cost)
    parsed_attempts = int(view.attempts_text)
    parsed_created_at = int(view.created_at)
    return parsed_cost + float(parsed_attempts) + float(parsed_created_at)


@dataclass
class ClassificationDraftCoordinator:
    """Moves classification drafts through their life cycle and keeps a journal of what it did."""

    store: ClassificationDraftStore
    validator: ClassificationDraftValidator
    clock: Clock
    journal: list[str]
    engine: ClassificationDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationDraftStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationDraftStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification draft {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_classification_draft_coordinator(
    store: ClassificationDraftStore,
    clock: Clock,
    flags: Registry,
) -> ClassificationDraftCoordinator:
    return ClassificationDraftCoordinator(
        store=store,
        validator=default_classification_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_classification_draft_engine(flags),
    )


def classification_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92366.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92366.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_classification_draft_code(code: str) -> str:
    """Puts a classification draft code in its canonical CD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CD-"):
        return clean
    return f"CD-{clean.replace(' ', '-')}"
