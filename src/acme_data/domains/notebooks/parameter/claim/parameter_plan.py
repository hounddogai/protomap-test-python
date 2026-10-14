"""Parameter plans: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.rollup.notebook_manifest import notebook_manifest_bucket
from acme_data.domains.notebooks.notebook.rollup.notebook_score import NotebookScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ParameterPlanStatus(StrEnum):
    """Where a parameter plan is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ParameterPlan:
    """A parameter plan as the parameter team keeps it."""

    code: str
    title: str
    version: int
    revision: int
    limit: int
    sequence: int
    name: str
    sample_rate: float
    window_days: int
    drift: float
    status: ParameterPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterPlanStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ParameterPlanStatus) -> bool:
        match self.status:
            case ParameterPlanStatus.NEW:
                match next_:
                    case ParameterPlanStatus.QUEUED:
                        return True
                return False
            case ParameterPlanStatus.QUEUED:
                match next_:
                    case ParameterPlanStatus.RUNNING | ParameterPlanStatus.DONE:
                        return True
                return False
            case ParameterPlanStatus.RUNNING:
                match next_:
                    case ParameterPlanStatus.DONE:
                        return True
                return False
            case ParameterPlanStatus.DONE:
                return next_ == ParameterPlanStatus.FAILED
        return False

    def move_to(self, next_: ParameterPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_total(self) -> float:
        return round(float(self.version) + float(self.revision), 2)

    def copy(self) -> ParameterPlan:
        return ParameterPlan(
            code=self.code,
            title=self.title,
            version=self.version,
            revision=self.revision,
            limit=self.limit,
            sequence=self.sequence,
            name=self.name,
            sample_rate=self.sample_rate,
            window_days=self.window_days,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_parameter_plan(code: str, title: str) -> ParameterPlan:
    """Starts a parameter plan in status new."""
    return ParameterPlan(
        code=code,
        title=title,
        version=0,
        revision=0,
        limit=0,
        sequence=0,
        name="",
        sample_rate=0.0,
        window_days=0,
        drift=0.0,
        status=ParameterPlanStatus.NEW,
    )


class ParameterPlanRule(Protocol):
    """A rule a parameter plan must pass. Check returns its problems, or none."""

    def check(self, item: ParameterPlan) -> list[str]: ...


@dataclass
class ParameterPlanAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ParameterPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class ParameterPlanCodePrefixRule:
    prefix: str

    def check(self, item: ParameterPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ParameterPlanCodeLengthRule:
    max_length: int

    def check(self, item: ParameterPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterPlanRequiredNameRule:
    message: str

    def check(self, item: ParameterPlan) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterPlanLimitRangeRule:
    min: int
    max: int

    def check(self, item: ParameterPlan) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ParameterPlanValidator:
    """Runs every rule of a parameter plan."""

    rules: list[ParameterPlanRule]

    def validate(self, item: ParameterPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ParameterPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_plan_validator() -> ParameterPlanValidator:
    return ParameterPlanValidator(
        rules=[ParameterPlanAllowedCodeRule(allowed=["primary", "manual"]), ParameterPlanCodePrefixRule(prefix="OPS"), ParameterPlanCodeLengthRule(max_length=120), ParameterPlanRequiredNameRule(message="parameter plan needs an entry"), ParameterPlanLimitRangeRule(min=32, max=64)],
    )


class ParameterPlanStore(Protocol):
    """Keeps parameter plans by code."""

    def find(self, code: str) -> ParameterPlan | None: ...

    def save(self, item: ParameterPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterPlan]: ...


@dataclass
class MemoryParameterPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterPlan]
    order: list[str]

    def find(self, code: str) -> ParameterPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterPlan) -> None:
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

    def list(self) -> list[ParameterPlan]:
        out: list[ParameterPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_plan_store() -> ParameterPlanStore:
    return MemoryParameterPlanStore(items={}, order=[])


@dataclass
class CachedParameterPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterPlanStore
    entries: dict[str, ParameterPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterPlan]:
        return self.inner.list()


def new_cached_parameter_plan_store(inner: MemoryParameterPlanStore, ttl: int, clock: Clock) -> ParameterPlanStore:
    return CachedParameterPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterPlanQuery:
    """Selects parameter plans. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterPlan) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterPlan]) -> list[ParameterPlan]:
        matched: list[ParameterPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_plans(store: ParameterPlanStore, query: ParameterPlanQuery) -> list[ParameterPlan]:
    return query.apply(store.list())


class ParameterPlanStep(Protocol):
    """One step of the parameter plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterPlan, value: float) -> float: ...


@dataclass
class MinimumParameterPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ParameterPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapParameterPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ParameterPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentParameterPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ParameterPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ParameterPlanVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: ParameterPlan, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class RoundingParameterPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ParameterPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ParameterPlanEngine:
    """Runs the parameter plan steps in order and keeps a trace of each."""

    steps: list[ParameterPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ParameterPlan) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ParameterPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_parameter_plan_engine() -> ParameterPlanEngine:
    return ParameterPlanEngine(
        steps=[MinimumParameterPlanAdjuster(minimum=27.1), CapParameterPlanAdjuster(cap=4405.0), PercentParameterPlanAdjuster(percent=5.3), ParameterPlanVersionOffsetAdjuster(weight=1.14), RoundingParameterPlanAdjuster(step=0.05)],
        trace=[],
        floor=0.5,
        ceiling=34913.2,
    )


@dataclass
class ParameterPlanView:
    """How screens and exports show a parameter plan."""

    code: str
    title: str
    version: str
    revision: str
    limit: str
    sequence: str
    name_text: str
    sample_rate_text: str
    window_days: str
    drift: str
    status_label: str


def to_parameter_plan_view(item: ParameterPlan) -> ParameterPlanView:
    return ParameterPlanView(
        code=item.code,
        title=truncate(item.title, 80),
        version=str(item.version),
        revision=str(item.revision),
        limit=str(item.limit),
        sequence=str(item.sequence),
        name_text=item.name,
        sample_rate_text=format(item.sample_rate, ".2f"),
        window_days=str(item.window_days),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_plan_views(items: list[ParameterPlan]) -> list[ParameterPlanView]:
    views: list[ParameterPlanView] = []
    for item in items:
        views.append(to_parameter_plan_view(item))
    return views


def sum_parameter_plan_view(view: ParameterPlanView) -> float:
    parsed_version = int(view.version)
    parsed_revision = int(view.revision)
    parsed_limit = int(view.limit)
    return float(parsed_version) + float(parsed_revision) + float(parsed_limit)


@dataclass
class ParameterPlanDesk:
    """Moves parameter plans through their life cycle and keeps a journal of what it did."""

    store: ParameterPlanStore
    validator: ParameterPlanValidator
    clock: Clock
    journal: list[str]
    engine: ParameterPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(ParameterPlanStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ParameterPlanStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter plan {code} not found")
        result = self.engine.run(item)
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


def new_parameter_plan_desk(store: ParameterPlanStore, clock: Clock) -> ParameterPlanDesk:
    return ParameterPlanDesk(
        store=store,
        validator=default_parameter_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_parameter_plan_engine(),
    )


def parameter_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def parameter_plan_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def parameter_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_notebook_scores_for_plan(items: list[NotebookScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_parameter_plans_from_score(items: list[NotebookScore]) -> list[ParameterPlan]:
    out: list[ParameterPlan] = []
    for item in items:
        derived = new_parameter_plan(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_parameter_plan(item: ParameterPlan) -> str:
    return notebook_manifest_bucket(item.net_total())
