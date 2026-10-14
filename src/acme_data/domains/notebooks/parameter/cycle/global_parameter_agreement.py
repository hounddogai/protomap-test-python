"""Global parameter agreements: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalParameterAgreementStatus(StrEnum):
    """Where a global parameter agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalParameterAgreement:
    """A global parameter agreement as the parameter team keeps it."""

    code: str
    label: str
    window_days: int
    notes: str
    tags: list[str]
    quantity: int
    freshness_hours: int
    partition: str
    title: str
    dataset_id: str
    budget: float
    status: GlobalParameterAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalParameterAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalParameterAgreementStatus) -> bool:
        match self.status:
            case GlobalParameterAgreementStatus.NEW:
                return next_ == GlobalParameterAgreementStatus.RUNNING or next_ == GlobalParameterAgreementStatus.DONE
            case GlobalParameterAgreementStatus.QUEUED:
                return next_ == GlobalParameterAgreementStatus.FAILED
            case GlobalParameterAgreementStatus.RUNNING:
                match next_:
                    case GlobalParameterAgreementStatus.FAILED:
                        return True
                return False
            case GlobalParameterAgreementStatus.DONE:
                match next_:
                    case GlobalParameterAgreementStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalParameterAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global parameter agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_volume(self) -> float:
        return round(float(self.window_days) * self.budget, 2)

    def copy(self) -> GlobalParameterAgreement:
        return GlobalParameterAgreement(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            notes=self.notes,
            tags=self.tags,
            quantity=self.quantity,
            freshness_hours=self.freshness_hours,
            partition=self.partition,
            title=self.title,
            dataset_id=self.dataset_id,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_parameter_agreement(code: str, label: str) -> GlobalParameterAgreement:
    """Starts a global parameter agreement in status new."""
    return GlobalParameterAgreement(
        code=code,
        label=label,
        window_days=0,
        notes="",
        tags=[],
        quantity=0,
        freshness_hours=0,
        partition="",
        title="",
        dataset_id="",
        budget=0.0,
        status=GlobalParameterAgreementStatus.NEW,
    )


class GlobalParameterAgreementRule(Protocol):
    """A rule a global parameter agreement must pass. Check returns its problems, or none."""

    def check(self, item: GlobalParameterAgreement) -> list[str]: ...


@dataclass
class GlobalParameterAgreementLabelLengthRule:
    max_length: int

    def check(self, item: GlobalParameterAgreement) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalParameterAgreementRequiredCodeRule:
    message: str

    def check(self, item: GlobalParameterAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalParameterAgreementBudgetRangeRule:
    min: float
    max: float

    def check(self, item: GlobalParameterAgreement) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalParameterAgreementNotesLengthRule:
    max_length: int

    def check(self, item: GlobalParameterAgreement) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalParameterAgreementValidator:
    """Runs every rule of a global parameter agreement."""

    rules: list[GlobalParameterAgreementRule]

    def validate(self, item: GlobalParameterAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalParameterAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalParameterAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_parameter_agreement_validator() -> GlobalParameterAgreementValidator:
    return GlobalParameterAgreementValidator(
        rules=[GlobalParameterAgreementLabelLengthRule(max_length=80), GlobalParameterAgreementRequiredCodeRule(message="global parameter agreement needs an entry"), GlobalParameterAgreementBudgetRangeRule(min=8.0, max=159.2), GlobalParameterAgreementNotesLengthRule(max_length=255)],
    )


class GlobalParameterAgreementStore(Protocol):
    """Keeps global parameter agreements by code."""

    def find(self, code: str) -> GlobalParameterAgreement | None: ...

    def save(self, item: GlobalParameterAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalParameterAgreement]: ...


@dataclass
class MemoryGlobalParameterAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalParameterAgreement]
    order: list[str]

    def find(self, code: str) -> GlobalParameterAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalParameterAgreement) -> None:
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

    def list(self) -> list[GlobalParameterAgreement]:
        out: list[GlobalParameterAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_parameter_agreement_store() -> GlobalParameterAgreementStore:
    return MemoryGlobalParameterAgreementStore(items={}, order=[])


@dataclass
class CachedGlobalParameterAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalParameterAgreementStore
    entries: dict[str, GlobalParameterAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalParameterAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalParameterAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalParameterAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalParameterAgreement]:
        return self.inner.list()


def new_cached_global_parameter_agreement_store(
    inner: MemoryGlobalParameterAgreementStore,
    ttl: int,
    clock: Clock,
) -> GlobalParameterAgreementStore:
    return CachedGlobalParameterAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalParameterAgreementQuery:
    """Selects global parameter agreements. Empty fields match all."""

    label: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalParameterAgreement) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalParameterAgreement]) -> list[GlobalParameterAgreement]:
        matched: list[GlobalParameterAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_parameter_agreements(
    store: GlobalParameterAgreementStore,
    query: GlobalParameterAgreementQuery,
) -> list[GlobalParameterAgreement]:
    return query.apply(store.list())


class GlobalParameterAgreementStep(Protocol):
    """One step of the global parameter agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalParameterAgreement, value: float) -> float: ...


@dataclass
class PercentGlobalParameterAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalParameterAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalParameterAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalParameterAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredGlobalParameterAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalParameterAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingGlobalParameterAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalParameterAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapGlobalParameterAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalParameterAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalParameterAgreementEngine:
    """Runs the global parameter agreement steps in order and keeps a trace of each."""

    steps: list[GlobalParameterAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalParameterAgreement) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[GlobalParameterAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_parameter_agreement_engine() -> GlobalParameterAgreementEngine:
    return GlobalParameterAgreementEngine(
        steps=[PercentGlobalParameterAgreementAdjuster(percent=6.0), MinimumGlobalParameterAgreementAdjuster(minimum=15.1), TieredGlobalParameterAgreementAdjuster(bounds=[1527.0, 2997.0, 9764.0], rates=[0.97, 0.9, 0.83]), RoundingGlobalParameterAgreementAdjuster(step=0.5), CapGlobalParameterAgreementAdjuster(cap=22236.0)],
        trace=[],
        floor=0.1,
        ceiling=68853.8,
    )


@dataclass
class GlobalParameterAgreementReport:
    """Totals of global parameter agreements by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_global_parameter_agreement_report(
    title: str,
    items: list[GlobalParameterAgreement],
    clock: Clock,
) -> GlobalParameterAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return GlobalParameterAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalParameterAgreementCoordinator:
    """Moves global parameter agreements through their life cycle and keeps a journal of what it did."""

    store: GlobalParameterAgreementStore
    validator: GlobalParameterAgreementValidator
    clock: Clock
    journal: list[str]
    engine: GlobalParameterAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global parameter agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalParameterAgreementStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global parameter agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalParameterAgreementStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global parameter agreement {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_global_parameter_agreement_coordinator(
    store: GlobalParameterAgreementStore,
    clock: Clock,
) -> GlobalParameterAgreementCoordinator:
    return GlobalParameterAgreementCoordinator(
        store=store,
        validator=default_global_parameter_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_global_parameter_agreement_engine(),
    )


def global_parameter_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_global_parameter_agreement_code(code: str) -> str:
    """Puts a global parameter agreement code in its canonical GPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GPA-"):
        return clean
    return f"GPA-{clean.replace(' ', '-')}"


def classify_global_parameter_agreement(score: float) -> str:
    """Names the band a global parameter agreement score falls in."""
    if score < 53.1:
        return "critical"
    if score < 67.2:
        return "low"
    if score < 68.4:
        return "watch"
    if score < 82.2:
        return "ok"
    return "medium"


def global_parameter_agreement_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
