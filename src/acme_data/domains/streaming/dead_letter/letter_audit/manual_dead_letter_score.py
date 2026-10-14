"""Manual dead letter scores: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class ManualDeadLetterScoreStatus(StrEnum):
    """Where a manual dead letter score is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualDeadLetterScore:
    """One manual dead letter score, with what the planners need to act on it."""

    code: str
    title: str
    floor_value: float
    contact_email: str
    window_days: int
    priority: int
    partition: str
    expires_at: int
    margin: float
    status: ManualDeadLetterScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualDeadLetterScoreStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualDeadLetterScoreStatus) -> bool:
        match self.status:
            case ManualDeadLetterScoreStatus.PROPOSED:
                match next_:
                    case ManualDeadLetterScoreStatus.WITHDRAWN:
                        return True
                return False
            case ManualDeadLetterScoreStatus.APPROVED:
                return next_ == ManualDeadLetterScoreStatus.REJECTED or next_ == ManualDeadLetterScoreStatus.WITHDRAWN
            case ManualDeadLetterScoreStatus.REJECTED:
                return next_ == ManualDeadLetterScoreStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualDeadLetterScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual dead letter score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_total(self) -> float:
        return round(float(self.priority) + self.margin, 2)

    def copy(self) -> ManualDeadLetterScore:
        return ManualDeadLetterScore(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            contact_email=self.contact_email,
            window_days=self.window_days,
            priority=self.priority,
            partition=self.partition,
            expires_at=self.expires_at,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_dead_letter_score(code: str, title: str) -> ManualDeadLetterScore:
    """Starts a manual dead letter score in status proposed."""
    return ManualDeadLetterScore(
        code=code,
        title=title,
        floor_value=0.0,
        contact_email="",
        window_days=0,
        priority=0,
        partition="",
        expires_at=0,
        margin=0.0,
        status=ManualDeadLetterScoreStatus.PROPOSED,
    )


class ManualDeadLetterScoreRule(Protocol):
    """A rule a manual dead letter score must pass. Check returns its problems, or none."""

    def check(self, item: ManualDeadLetterScore) -> list[str]: ...


@dataclass
class ManualDeadLetterScoreRequiredPartitionRule:
    message: str

    def check(self, item: ManualDeadLetterScore) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualDeadLetterScoreCodeLengthRule:
    max_length: int

    def check(self, item: ManualDeadLetterScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDeadLetterScoreContactEmailLengthRule:
    max_length: int

    def check(self, item: ManualDeadLetterScore) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDeadLetterScoreExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualDeadLetterScore) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class ManualDeadLetterScoreWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: ManualDeadLetterScore) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualDeadLetterScoreRequiredContactEmailRule:
    message: str

    def check(self, item: ManualDeadLetterScore) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualDeadLetterScoreValidator:
    """Runs every rule of a manual dead letter score."""

    rules: list[ManualDeadLetterScoreRule]

    def validate(self, item: ManualDeadLetterScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualDeadLetterScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualDeadLetterScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_dead_letter_score_validator() -> ManualDeadLetterScoreValidator:
    return ManualDeadLetterScoreValidator(
        rules=[ManualDeadLetterScoreRequiredPartitionRule(message="manual dead letter score needs an entry"), ManualDeadLetterScoreCodeLengthRule(max_length=64), ManualDeadLetterScoreContactEmailLengthRule(max_length=32), ManualDeadLetterScoreExpiresAtRangeRule(min=64, max=80), ManualDeadLetterScoreWindowDaysRangeRule(min=3600, max=86400), ManualDeadLetterScoreRequiredContactEmailRule(message="manual dead letter score needs a value")],
    )


class ManualDeadLetterScoreStore(Protocol):
    """Keeps manual dead letter scores by code."""

    def find(self, code: str) -> ManualDeadLetterScore | None: ...

    def save(self, item: ManualDeadLetterScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualDeadLetterScore]: ...


@dataclass
class MemoryManualDeadLetterScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualDeadLetterScore]
    order: list[str]

    def find(self, code: str) -> ManualDeadLetterScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualDeadLetterScore) -> None:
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

    def list(self) -> list[ManualDeadLetterScore]:
        out: list[ManualDeadLetterScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_dead_letter_score_store() -> ManualDeadLetterScoreStore:
    return MemoryManualDeadLetterScoreStore(items={}, order=[])


@dataclass
class CachedManualDeadLetterScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualDeadLetterScoreStore
    entries: dict[str, ManualDeadLetterScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualDeadLetterScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualDeadLetterScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualDeadLetterScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualDeadLetterScore]:
        return self.inner.list()


def new_cached_manual_dead_letter_score_store(
    inner: MemoryManualDeadLetterScoreStore,
    ttl: int,
    clock: Clock,
) -> ManualDeadLetterScoreStore:
    return CachedManualDeadLetterScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualDeadLetterScoreQuery:
    """Selects manual dead letter scores. Empty fields match all."""

    title: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualDeadLetterScore) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualDeadLetterScore]) -> list[ManualDeadLetterScore]:
        matched: list[ManualDeadLetterScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_dead_letter_scores(
    store: ManualDeadLetterScoreStore,
    query: ManualDeadLetterScoreQuery,
) -> list[ManualDeadLetterScore]:
    return query.apply(store.list())


class ManualDeadLetterScoreModifier(Protocol):
    """One step of the manual dead letter score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualDeadLetterScore, value: float) -> float: ...


@dataclass
class PercentManualDeadLetterScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualDeadLetterScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualDeadLetterScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualDeadLetterScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedManualDeadLetterScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualDeadLetterScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleManualDeadLetterScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ManualDeadLetterScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualDeadLetterScoreEngine:
    """Runs the manual dead letter score steps in order and keeps a trace of each."""

    steps: list[ManualDeadLetterScoreModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualDeadLetterScore) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualDeadLetterScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_dead_letter_score_engine(flags: Registry) -> ManualDeadLetterScoreEngine:
    return ManualDeadLetterScoreEngine(
        steps=[PercentManualDeadLetterScoreAdjuster(percent=15.8), MinimumManualDeadLetterScoreAdjuster(minimum=25.5), FlaggedManualDeadLetterScoreAdjuster(flags=flags, flag="manual-dead-letter-score-legacy", percent=-4.9), TitleManualDeadLetterScoreAdjuster(factors={"west": 0.9})],
        trace=[],
        floor=0.8,
        ceiling=94988.2,
    )


@dataclass
class ManualDeadLetterScoreView:
    """How screens and exports show a manual dead letter score."""

    code: str
    title: str
    floor_value_text: str
    contact_email: str
    window_days: str
    priority_text: str
    partition: str
    expires_at_text: str
    margin: str
    status_label: str


def to_manual_dead_letter_score_view(item: ManualDeadLetterScore) -> ManualDeadLetterScoreView:
    return ManualDeadLetterScoreView(
        code=item.code,
        title=truncate(item.title, 120),
        floor_value_text=format(item.floor_value, ".2f"),
        contact_email=item.contact_email,
        window_days=str(item.window_days),
        priority_text=str(item.priority),
        partition=item.partition,
        expires_at_text=str(item.expires_at),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_dead_letter_score_views(items: list[ManualDeadLetterScore]) -> list[ManualDeadLetterScoreView]:
    views: list[ManualDeadLetterScoreView] = []
    for item in items:
        views.append(to_manual_dead_letter_score_view(item))
    return views


def sum_manual_dead_letter_score_view(view: ManualDeadLetterScoreView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    parsed_window_days = int(view.window_days)
    parsed_priority = int(view.priority_text)
    return parsed_floor_value + float(parsed_window_days) + float(parsed_priority)


@dataclass
class ManualDeadLetterScoreWorkflow:
    """Moves manual dead letter scores through their life cycle and keeps a journal of what it did."""

    store: ManualDeadLetterScoreStore
    validator: ManualDeadLetterScoreValidator
    clock: Clock
    journal: list[str]
    engine: ManualDeadLetterScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual dead letter score {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualDeadLetterScoreStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual dead letter score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualDeadLetterScoreStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual dead letter score {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_dead_letter_score_workflow(
    store: ManualDeadLetterScoreStore,
    clock: Clock,
    flags: Registry,
) -> ManualDeadLetterScoreWorkflow:
    return ManualDeadLetterScoreWorkflow(
        store=store,
        validator=default_manual_dead_letter_score_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_dead_letter_score_engine(flags),
    )


def merge_manual_dead_letter_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_manual_dead_letter_score(score: float) -> str:
    """Names the band a manual dead letter score score falls in."""
    if score < 16.1:
        return "minimal"
    if score < 35.2:
        return "high"
    if score < 78.3:
        return "critical"
    return "medium"
