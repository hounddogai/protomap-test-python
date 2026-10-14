"""Primary schedule scores: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.baseline.batched_cell_run_mapping import BatchedCellRunMapping
from acme_data.domains.notebooks.cell_run.baseline.manual_cell_run_cycle import manual_cell_run_cycle_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimaryScheduleScoreStatus(StrEnum):
    """Where a primary schedule score is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryScheduleScore:
    """One primary schedule score, with what the planners need to act on it."""

    code: str
    title: str
    version: int
    model_id: str
    attributes: dict[str, str]
    status: PrimaryScheduleScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryScheduleScoreStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryScheduleScoreStatus) -> bool:
        match self.status:
            case PrimaryScheduleScoreStatus.NEW:
                return next_ == PrimaryScheduleScoreStatus.RUNNING or next_ == PrimaryScheduleScoreStatus.DONE
            case PrimaryScheduleScoreStatus.QUEUED:
                match next_:
                    case PrimaryScheduleScoreStatus.DONE | PrimaryScheduleScoreStatus.FAILED:
                        return True
                return False
            case PrimaryScheduleScoreStatus.RUNNING:
                return next_ == PrimaryScheduleScoreStatus.DONE or next_ == PrimaryScheduleScoreStatus.FAILED
            case PrimaryScheduleScoreStatus.DONE:
                return next_ == PrimaryScheduleScoreStatus.FAILED
        return False

    def move_to(self, next_: PrimaryScheduleScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary schedule score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.version)

    def copy(self) -> PrimaryScheduleScore:
        return PrimaryScheduleScore(
            code=self.code,
            title=self.title,
            version=self.version,
            model_id=self.model_id,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_schedule_score(code: str, title: str) -> PrimaryScheduleScore:
    """Starts a primary schedule score in status new."""
    return PrimaryScheduleScore(
        code=code,
        title=title,
        version=0,
        model_id="",
        attributes={},
        status=PrimaryScheduleScoreStatus.NEW,
    )


class PrimaryScheduleScoreRule(Protocol):
    """A rule a primary schedule score must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryScheduleScore) -> list[str]: ...


@dataclass
class PrimaryScheduleScoreRequiredTitleRule:
    message: str

    def check(self, item: PrimaryScheduleScore) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryScheduleScoreModelIdLengthRule:
    max_length: int

    def check(self, item: PrimaryScheduleScore) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryScheduleScoreCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryScheduleScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryScheduleScoreCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryScheduleScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryScheduleScoreValidator:
    """Runs every rule of a primary schedule score."""

    rules: list[PrimaryScheduleScoreRule]

    def validate(self, item: PrimaryScheduleScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryScheduleScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryScheduleScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_schedule_score_validator() -> PrimaryScheduleScoreValidator:
    return PrimaryScheduleScoreValidator(
        rules=[PrimaryScheduleScoreRequiredTitleRule(message="primary schedule score needs this field"), PrimaryScheduleScoreModelIdLengthRule(max_length=80), PrimaryScheduleScoreCodePrefixRule(prefix="REF"), PrimaryScheduleScoreCodeLengthRule(max_length=80)],
    )


class PrimaryScheduleScoreStore(Protocol):
    """Keeps primary schedule scores by code."""

    def find(self, code: str) -> PrimaryScheduleScore | None: ...

    def save(self, item: PrimaryScheduleScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryScheduleScore]: ...


@dataclass
class MemoryPrimaryScheduleScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryScheduleScore]
    order: list[str]

    def find(self, code: str) -> PrimaryScheduleScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryScheduleScore) -> None:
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

    def list(self) -> list[PrimaryScheduleScore]:
        out: list[PrimaryScheduleScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_schedule_score_store() -> PrimaryScheduleScoreStore:
    return MemoryPrimaryScheduleScoreStore(items={}, order=[])


@dataclass
class CachedPrimaryScheduleScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryScheduleScoreStore
    entries: dict[str, PrimaryScheduleScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryScheduleScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryScheduleScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryScheduleScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryScheduleScore]:
        return self.inner.list()


def new_cached_primary_schedule_score_store(
    inner: MemoryPrimaryScheduleScoreStore,
    ttl: int,
    clock: Clock,
) -> PrimaryScheduleScoreStore:
    return CachedPrimaryScheduleScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryScheduleScoreQuery:
    """Selects primary schedule scores. Empty fields match all."""

    title: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryScheduleScore) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryScheduleScore]) -> list[PrimaryScheduleScore]:
        matched: list[PrimaryScheduleScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_schedule_scores(
    store: PrimaryScheduleScoreStore,
    query: PrimaryScheduleScoreQuery,
) -> list[PrimaryScheduleScore]:
    return query.apply(store.list())


class PrimaryScheduleScoreAdjuster(Protocol):
    """One step of the primary schedule score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryScheduleScore, value: float) -> float: ...


@dataclass
class MinimumPrimaryScheduleScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryScheduleScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitlePrimaryScheduleScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PrimaryScheduleScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPrimaryScheduleScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryScheduleScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPrimaryScheduleScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryScheduleScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryScheduleScoreEngine:
    """Runs the primary schedule score steps in order and keeps a trace of each."""

    steps: list[PrimaryScheduleScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryScheduleScore) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[PrimaryScheduleScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_schedule_score_engine() -> PrimaryScheduleScoreEngine:
    return PrimaryScheduleScoreEngine(
        steps=[MinimumPrimaryScheduleScoreAdjuster(minimum=31.4), TitlePrimaryScheduleScoreAdjuster(factors={"west": 1.34}), RoundingPrimaryScheduleScoreAdjuster(step=0.5), TieredPrimaryScheduleScoreAdjuster(bounds=[3188.0, 5417.0], rates=[0.82, 0.95])],
        trace=[],
        floor=2.8,
        ceiling=86862.2,
    )


@dataclass
class PrimaryScheduleScoreView:
    """How screens and exports show a primary schedule score."""

    code: str
    title: str
    version: str
    model_id: str
    status_label: str


def to_primary_schedule_score_view(item: PrimaryScheduleScore) -> PrimaryScheduleScoreView:
    return PrimaryScheduleScoreView(
        code=truncate(item.code, 80),
        title=truncate(item.title, 64),
        version=str(item.version),
        model_id=truncate(item.model_id, 40),
        status_label=f"{item.status}".upper(),
    )


def to_primary_schedule_score_views(items: list[PrimaryScheduleScore]) -> list[PrimaryScheduleScoreView]:
    views: list[PrimaryScheduleScoreView] = []
    for item in items:
        views.append(to_primary_schedule_score_view(item))
    return views


def sum_primary_schedule_score_view(view: PrimaryScheduleScoreView) -> float:
    parsed_version = int(view.version)
    return float(parsed_version)


@dataclass
class PrimaryScheduleScoreManager:
    """Moves primary schedule scores through their life cycle and keeps a journal of what it did."""

    store: PrimaryScheduleScoreStore
    validator: PrimaryScheduleScoreValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryScheduleScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary schedule score {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryScheduleScoreStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary schedule score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryScheduleScoreStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary schedule score {code} not found")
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


def new_primary_schedule_score_manager(
    store: PrimaryScheduleScoreStore,
    clock: Clock,
) -> PrimaryScheduleScoreManager:
    return PrimaryScheduleScoreManager(
        store=store,
        validator=default_primary_schedule_score_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_schedule_score_engine(),
    )


def probe_primary_schedule_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-schedule-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_schedule_score_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def primary_schedule_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85595.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85595.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_batched_cell_run_mappings_for_score(items: list[BatchedCellRunMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_primary_schedule_scores_from_mapping(items: list[BatchedCellRunMapping]) -> list[PrimaryScheduleScore]:
    out: list[PrimaryScheduleScore] = []
    for item in items:
        derived = new_primary_schedule_score(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_primary_schedule_score(item: PrimaryScheduleScore) -> str:
    return manual_cell_run_cycle_bucket(item.measured_value())
