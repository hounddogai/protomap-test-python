"""Join path rules: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class JoinPathRuleStatus(StrEnum):
    """Where a join path rule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class JoinPathRule:
    """A join path rule as the join path team keeps it."""

    code: str
    label: str
    version: int
    sample_rate: float
    notes: str
    visible: bool
    threshold: float
    margin: float
    maximum: float
    source: str
    status: JoinPathRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathRuleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: JoinPathRuleStatus) -> bool:
        match self.status:
            case JoinPathRuleStatus.PLANNED:
                match next_:
                    case JoinPathRuleStatus.COMPLETED:
                        return True
                return False
            case JoinPathRuleStatus.SCHEDULED:
                match next_:
                    case JoinPathRuleStatus.CANCELLED:
                        return True
                return False
            case JoinPathRuleStatus.IN_PROGRESS:
                match next_:
                    case JoinPathRuleStatus.COMPLETED | JoinPathRuleStatus.CANCELLED:
                        return True
                return False
            case JoinPathRuleStatus.COMPLETED:
                match next_:
                    case JoinPathRuleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_exposure(self) -> float:
        return round(self.maximum + self.margin, 2)

    def copy(self) -> JoinPathRule:
        return JoinPathRule(
            code=self.code,
            label=self.label,
            version=self.version,
            sample_rate=self.sample_rate,
            notes=self.notes,
            visible=self.visible,
            threshold=self.threshold,
            margin=self.margin,
            maximum=self.maximum,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_join_path_rule(code: str, label: str) -> JoinPathRule:
    """Starts a join path rule in status planned."""
    return JoinPathRule(
        code=code,
        label=label,
        version=0,
        sample_rate=0.0,
        notes="",
        visible=False,
        threshold=0.0,
        margin=0.0,
        maximum=0.0,
        source="",
        status=JoinPathRuleStatus.PLANNED,
    )


class JoinPathRuleRule(Protocol):
    """A rule a join path rule must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathRule) -> list[str]: ...


@dataclass
class JoinPathRuleSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: JoinPathRule) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class JoinPathRuleRequiredCodeRule:
    message: str

    def check(self, item: JoinPathRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathRuleCodeLengthRule:
    max_length: int

    def check(self, item: JoinPathRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathRuleNotesLengthRule:
    max_length: int

    def check(self, item: JoinPathRule) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathRuleValidator:
    """Runs every rule of a join path rule."""

    rules: list[JoinPathRuleRule]

    def validate(self, item: JoinPathRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: JoinPathRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_rule_validator() -> JoinPathRuleValidator:
    return JoinPathRuleValidator(
        rules=[JoinPathRuleSampleRateRangeRule(min=0.0, max=4099.6), JoinPathRuleRequiredCodeRule(message="join path rule needs a value"), JoinPathRuleCodeLengthRule(max_length=86400), JoinPathRuleNotesLengthRule(max_length=255)],
    )


class JoinPathRuleStore(Protocol):
    """Keeps join path rules by code."""

    def find(self, code: str) -> JoinPathRule | None: ...

    def save(self, item: JoinPathRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathRule]: ...


@dataclass
class MemoryJoinPathRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathRule]
    order: list[str]

    def find(self, code: str) -> JoinPathRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathRule) -> None:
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

    def list(self) -> list[JoinPathRule]:
        out: list[JoinPathRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_rule_store() -> JoinPathRuleStore:
    return MemoryJoinPathRuleStore(items={}, order=[])


@dataclass
class CachedJoinPathRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathRuleStore
    entries: dict[str, JoinPathRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathRule]:
        return self.inner.list()


def new_cached_join_path_rule_store(inner: MemoryJoinPathRuleStore, ttl: int, clock: Clock) -> JoinPathRuleStore:
    return CachedJoinPathRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathRuleQuery:
    """Selects join path rules. Empty fields match all."""

    source: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathRule) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathRule]) -> list[JoinPathRule]:
        matched: list[JoinPathRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_rules(store: JoinPathRuleStore, query: JoinPathRuleQuery) -> list[JoinPathRule]:
    return query.apply(store.list())


class JoinPathRuleStep(Protocol):
    """One step of the join path rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathRule, value: float) -> float: ...


@dataclass
class SourceJoinPathRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: JoinPathRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentJoinPathRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: JoinPathRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumJoinPathRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: JoinPathRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class JoinPathRuleEngine:
    """Runs the join path rule steps in order and keeps a trace of each."""

    steps: list[JoinPathRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: JoinPathRule) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[JoinPathRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_join_path_rule_engine() -> JoinPathRuleEngine:
    return JoinPathRuleEngine(
        steps=[SourceJoinPathRuleAdjuster(factors={"south": 1.15}), PercentJoinPathRuleAdjuster(percent=12.0), MinimumJoinPathRuleAdjuster(minimum=11.8)],
        trace=[],
        floor=2.1,
        ceiling=69429.2,
    )


def merge_join_path_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_join_path_rule_code(code: str) -> str:
    """Puts a join path rule code in its canonical JPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("JPR-"):
        return clean
    return f"JPR-{clean.replace(' ', '-')}"
