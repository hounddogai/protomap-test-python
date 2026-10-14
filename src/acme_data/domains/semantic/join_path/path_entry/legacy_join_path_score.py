"""Legacy join path scores: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class LegacyJoinPathScoreStatus(StrEnum):
    """Where a legacy join path score is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyJoinPathScore:
    """A legacy join path score as the join path team keeps it."""

    code: str
    label: str
    notes: str
    bytes_scanned: int
    amount: float
    visible: bool
    threshold: float
    grace_days: int
    partition: str
    status: LegacyJoinPathScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyJoinPathScoreStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyJoinPathScoreStatus) -> bool:
        match self.status:
            case LegacyJoinPathScoreStatus.PLANNED:
                return next_ == LegacyJoinPathScoreStatus.COMPLETED or next_ == LegacyJoinPathScoreStatus.CANCELLED
            case LegacyJoinPathScoreStatus.SCHEDULED:
                match next_:
                    case LegacyJoinPathScoreStatus.IN_PROGRESS | LegacyJoinPathScoreStatus.COMPLETED:
                        return True
                return False
            case LegacyJoinPathScoreStatus.IN_PROGRESS:
                match next_:
                    case LegacyJoinPathScoreStatus.COMPLETED | LegacyJoinPathScoreStatus.CANCELLED:
                        return True
                return False
            case LegacyJoinPathScoreStatus.COMPLETED:
                return next_ == LegacyJoinPathScoreStatus.CANCELLED
        return False

    def move_to(self, next_: LegacyJoinPathScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy join path score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_total(self) -> float:
        return round(self.amount - float(self.bytes_scanned), 2)

    def copy(self) -> LegacyJoinPathScore:
        return LegacyJoinPathScore(
            code=self.code,
            label=self.label,
            notes=self.notes,
            bytes_scanned=self.bytes_scanned,
            amount=self.amount,
            visible=self.visible,
            threshold=self.threshold,
            grace_days=self.grace_days,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_join_path_score(code: str, label: str) -> LegacyJoinPathScore:
    """Starts a legacy join path score in status planned."""
    return LegacyJoinPathScore(
        code=code,
        label=label,
        notes="",
        bytes_scanned=0,
        amount=0.0,
        visible=False,
        threshold=0.0,
        grace_days=0,
        partition="",
        status=LegacyJoinPathScoreStatus.PLANNED,
    )


class LegacyJoinPathScoreRule(Protocol):
    """A rule a legacy join path score must pass. Check returns its problems, or none."""

    def check(self, item: LegacyJoinPathScore) -> list[str]: ...


@dataclass
class LegacyJoinPathScoreNotesLengthRule:
    max_length: int

    def check(self, item: LegacyJoinPathScore) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyJoinPathScoreGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: LegacyJoinPathScore) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyJoinPathScoreRequiredNotesRule:
    message: str

    def check(self, item: LegacyJoinPathScore) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyJoinPathScoreAllowedLabelRule:
    allowed: list[str]

    def check(self, item: LegacyJoinPathScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is not allowed"]
        return []


@dataclass
class LegacyJoinPathScoreValidator:
    """Runs every rule of a legacy join path score."""

    rules: list[LegacyJoinPathScoreRule]

    def validate(self, item: LegacyJoinPathScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyJoinPathScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyJoinPathScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_join_path_score_validator() -> LegacyJoinPathScoreValidator:
    return LegacyJoinPathScoreValidator(
        rules=[LegacyJoinPathScoreNotesLengthRule(max_length=32), LegacyJoinPathScoreGraceDaysRangeRule(min=255, max=255), LegacyJoinPathScoreRequiredNotesRule(message="legacy join path score needs a value"), LegacyJoinPathScoreAllowedLabelRule(allowed=["capped", "lenient"])],
    )


class LegacyJoinPathScoreStore(Protocol):
    """Keeps legacy join path scores by code."""

    def find(self, code: str) -> LegacyJoinPathScore | None: ...

    def save(self, item: LegacyJoinPathScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyJoinPathScore]: ...


@dataclass
class MemoryLegacyJoinPathScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyJoinPathScore]
    order: list[str]

    def find(self, code: str) -> LegacyJoinPathScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyJoinPathScore) -> None:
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

    def list(self) -> list[LegacyJoinPathScore]:
        out: list[LegacyJoinPathScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_join_path_score_store() -> LegacyJoinPathScoreStore:
    return MemoryLegacyJoinPathScoreStore(items={}, order=[])


@dataclass
class CachedLegacyJoinPathScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyJoinPathScoreStore
    entries: dict[str, LegacyJoinPathScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyJoinPathScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyJoinPathScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyJoinPathScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyJoinPathScore]:
        return self.inner.list()


def new_cached_legacy_join_path_score_store(
    inner: MemoryLegacyJoinPathScoreStore,
    ttl: int,
    clock: Clock,
) -> LegacyJoinPathScoreStore:
    return CachedLegacyJoinPathScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyJoinPathScoreQuery:
    """Selects legacy join path scores. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyJoinPathScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyJoinPathScore]) -> list[LegacyJoinPathScore]:
        matched: list[LegacyJoinPathScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_join_path_scores(
    store: LegacyJoinPathScoreStore,
    query: LegacyJoinPathScoreQuery,
) -> list[LegacyJoinPathScore]:
    return query.apply(store.list())


class LegacyJoinPathScoreAdjuster(Protocol):
    """One step of the legacy join path score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyJoinPathScore, value: float) -> float: ...


@dataclass
class CapLegacyJoinPathScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyJoinPathScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyJoinPathScoreAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: LegacyJoinPathScore, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class MinimumLegacyJoinPathScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyJoinPathScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyJoinPathScoreEngine:
    """Runs the legacy join path score steps in order and keeps a trace of each."""

    steps: list[LegacyJoinPathScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyJoinPathScore) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyJoinPathScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_join_path_score_engine() -> LegacyJoinPathScoreEngine:
    return LegacyJoinPathScoreEngine(
        steps=[CapLegacyJoinPathScoreAdjuster(cap=42931.0), LegacyJoinPathScoreAmountOffsetAdjuster(weight=1.49), MinimumLegacyJoinPathScoreAdjuster(minimum=19.7)],
        trace=[],
        floor=4.7,
        ceiling=26221.3,
    )


@dataclass
class LegacyJoinPathScoreView:
    """How screens and exports show a legacy join path score."""

    code_text: str
    label: str
    notes: str
    bytes_scanned: str
    amount: str
    visible: str
    threshold_text: str
    grace_days: str
    partition: str
    status_label: str


def to_legacy_join_path_score_view(item: LegacyJoinPathScore) -> LegacyJoinPathScoreView:
    return LegacyJoinPathScoreView(
        code_text=truncate(item.code, 120),
        label=item.label,
        notes=item.notes,
        bytes_scanned=str(item.bytes_scanned),
        amount=format(item.amount, ".2f"),
        visible=f"{item.visible}",
        threshold_text=format(item.threshold, ".2f"),
        grace_days=str(item.grace_days),
        partition=truncate(item.partition, 40),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_join_path_score_views(items: list[LegacyJoinPathScore]) -> list[LegacyJoinPathScoreView]:
    views: list[LegacyJoinPathScoreView] = []
    for item in items:
        views.append(to_legacy_join_path_score_view(item))
    return views


def sum_legacy_join_path_score_view(view: LegacyJoinPathScoreView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_amount = float(view.amount)
    parsed_threshold = float(view.threshold_text)
    return float(parsed_bytes_scanned) + parsed_amount + parsed_threshold


def normalize_legacy_join_path_score_code(code: str) -> str:
    """Puts a legacy join path score code in its canonical LJPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LJPS-"):
        return clean
    return f"LJPS-{clean.replace(' ', '-')}"


def merge_legacy_join_path_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_join_path_score_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def legacy_join_path_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31630.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31630.0:
            break
        spent += amount
        accepted += 1
    return accepted
