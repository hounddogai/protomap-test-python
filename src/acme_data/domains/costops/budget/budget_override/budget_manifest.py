"""Budget manifests: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BudgetManifestStatus(StrEnum):
    """Where a budget manifest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BudgetManifest:
    """A budget manifest. Its code is unique within a tenant."""

    code: str
    title: str
    score: float
    tags: list[str]
    archived: bool
    dataset_id: str
    budget: float
    schema_version: int
    visible: bool
    status: BudgetManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetManifestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BudgetManifestStatus) -> bool:
        match self.status:
            case BudgetManifestStatus.PROPOSED:
                return next_ == BudgetManifestStatus.REJECTED
            case BudgetManifestStatus.APPROVED:
                return next_ == BudgetManifestStatus.REJECTED or next_ == BudgetManifestStatus.WITHDRAWN
            case BudgetManifestStatus.REJECTED:
                match next_:
                    case BudgetManifestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_exposure(self) -> float:
        return round(self.budget * self.score, 2)

    def copy(self) -> BudgetManifest:
        return BudgetManifest(
            code=self.code,
            title=self.title,
            score=self.score,
            tags=self.tags,
            archived=self.archived,
            dataset_id=self.dataset_id,
            budget=self.budget,
            schema_version=self.schema_version,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_budget_manifest(code: str, title: str) -> BudgetManifest:
    """Starts a budget manifest in status proposed."""
    return BudgetManifest(
        code=code,
        title=title,
        score=0.0,
        tags=[],
        archived=False,
        dataset_id="",
        budget=0.0,
        schema_version=0,
        visible=False,
        status=BudgetManifestStatus.PROPOSED,
    )


class BudgetManifestRule(Protocol):
    """A rule a budget manifest must pass. Check returns its problems, or none."""

    def check(self, item: BudgetManifest) -> list[str]: ...


@dataclass
class BudgetManifestCodeLengthRule:
    max_length: int

    def check(self, item: BudgetManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetManifestRequiredCodeRule:
    message: str

    def check(self, item: BudgetManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetManifestRequiredDatasetIdRule:
    message: str

    def check(self, item: BudgetManifest) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetManifestCodePrefixRule:
    prefix: str

    def check(self, item: BudgetManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BudgetManifestValidator:
    """Runs every rule of a budget manifest."""

    rules: list[BudgetManifestRule]

    def validate(self, item: BudgetManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BudgetManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_manifest_validator() -> BudgetManifestValidator:
    return BudgetManifestValidator(
        rules=[BudgetManifestCodeLengthRule(max_length=16), BudgetManifestRequiredCodeRule(message="budget manifest needs a value"), BudgetManifestRequiredDatasetIdRule(message="budget manifest needs this field"), BudgetManifestCodePrefixRule(prefix="ACM")],
    )


class BudgetManifestStore(Protocol):
    """Keeps budget manifests by code."""

    def find(self, code: str) -> BudgetManifest | None: ...

    def save(self, item: BudgetManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetManifest]: ...


@dataclass
class MemoryBudgetManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetManifest]
    order: list[str]

    def find(self, code: str) -> BudgetManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetManifest) -> None:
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

    def list(self) -> list[BudgetManifest]:
        out: list[BudgetManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_manifest_store() -> BudgetManifestStore:
    return MemoryBudgetManifestStore(items={}, order=[])


@dataclass
class CachedBudgetManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetManifestStore
    entries: dict[str, BudgetManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetManifest]:
        return self.inner.list()


def new_cached_budget_manifest_store(
    inner: MemoryBudgetManifestStore,
    ttl: int,
    clock: Clock,
) -> BudgetManifestStore:
    return CachedBudgetManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetManifestQuery:
    """Selects budget manifests. Empty fields match all."""

    title: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetManifest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetManifest]) -> list[BudgetManifest]:
        matched: list[BudgetManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_manifests(store: BudgetManifestStore, query: BudgetManifestQuery) -> list[BudgetManifest]:
    return query.apply(store.list())


class BudgetManifestModifier(Protocol):
    """One step of the budget manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetManifest, value: float) -> float: ...


@dataclass
class FlaggedBudgetManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BudgetManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBudgetManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BudgetManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingBudgetManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BudgetManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumBudgetManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BudgetManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BudgetManifestEngine:
    """Runs the budget manifest steps in order and keeps a trace of each."""

    steps: list[BudgetManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BudgetManifest) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BudgetManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_budget_manifest_engine(flags: Registry) -> BudgetManifestEngine:
    return BudgetManifestEngine(
        steps=[FlaggedBudgetManifestAdjuster(flags=flags, flag="budget-manifest-batched", percent=-6.8), CapBudgetManifestAdjuster(cap=35686.0), RoundingBudgetManifestAdjuster(step=0.1), MinimumBudgetManifestAdjuster(minimum=19.6)],
        trace=[],
        floor=1.5,
        ceiling=55731.4,
    )


@dataclass
class BudgetManifestView:
    """How screens and exports show a budget manifest."""

    code: str
    title_text: str
    score: str
    archived: str
    dataset_id_text: str
    budget_text: str
    schema_version_text: str
    visible: str
    status_label: str


def to_budget_manifest_view(item: BudgetManifest) -> BudgetManifestView:
    return BudgetManifestView(
        code=item.code,
        title_text=item.title,
        score=format(item.score, ".2f"),
        archived=f"{item.archived}",
        dataset_id_text=truncate(item.dataset_id, 120),
        budget_text=format(item.budget, ".2f"),
        schema_version_text=str(item.schema_version),
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_budget_manifest_views(items: list[BudgetManifest]) -> list[BudgetManifestView]:
    views: list[BudgetManifestView] = []
    for item in items:
        views.append(to_budget_manifest_view(item))
    return views


def sum_budget_manifest_view(view: BudgetManifestView) -> float:
    parsed_score = float(view.score)
    parsed_budget = float(view.budget_text)
    parsed_schema_version = int(view.schema_version_text)
    return parsed_score + parsed_budget + float(parsed_schema_version)


@dataclass
class BudgetManifestReport:
    """Totals of budget manifests by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_budget_manifest_report(title: str, items: list[BudgetManifest], clock: Clock) -> BudgetManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return BudgetManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BudgetManifestDesk:
    """Moves budget manifests through their life cycle and keeps a journal of what it did."""

    store: BudgetManifestStore
    validator: BudgetManifestValidator
    clock: Clock
    journal: list[str]
    engine: BudgetManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(BudgetManifestStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BudgetManifestStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget manifest {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_budget_manifest_desk(store: BudgetManifestStore, clock: Clock, flags: Registry) -> BudgetManifestDesk:
    return BudgetManifestDesk(
        store=store,
        validator=default_budget_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_budget_manifest_engine(flags),
    )


def probe_budget_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("budget-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_budget_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def budget_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def budget_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 34382.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 34382.0:
            break
        spent += amount
        accepted += 1
    return accepted
