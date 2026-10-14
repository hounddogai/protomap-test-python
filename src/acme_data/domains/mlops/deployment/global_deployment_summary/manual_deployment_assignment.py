"""Manual deployment assignments: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.mapping.manual_shadow_record import normalize_manual_shadow_record_code
from acme_data.domains.mlops.shadow.mapping.manual_shadow_review import ManualShadowReview
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualDeploymentAssignmentStatus(StrEnum):
    """Where a manual deployment assignment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualDeploymentAssignment:
    """A manual deployment assignment as the deployment team keeps it."""

    code: str
    label: str
    column: str
    attributes: dict[str, str]
    retries: int
    status: ManualDeploymentAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualDeploymentAssignmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualDeploymentAssignmentStatus) -> bool:
        match self.status:
            case ManualDeploymentAssignmentStatus.DRAFT:
                match next_:
                    case ManualDeploymentAssignmentStatus.SUSPENDED | ManualDeploymentAssignmentStatus.CLOSED:
                        return True
                return False
            case ManualDeploymentAssignmentStatus.PENDING:
                return next_ == ManualDeploymentAssignmentStatus.SUSPENDED or next_ == ManualDeploymentAssignmentStatus.CLOSED
            case ManualDeploymentAssignmentStatus.ACTIVE:
                return next_ == ManualDeploymentAssignmentStatus.CLOSED
            case ManualDeploymentAssignmentStatus.SUSPENDED:
                return next_ == ManualDeploymentAssignmentStatus.CLOSED
        return False

    def move_to(self, next_: ManualDeploymentAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual deployment assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> ManualDeploymentAssignment:
        return ManualDeploymentAssignment(
            code=self.code,
            label=self.label,
            column=self.column,
            attributes=self.attributes,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_deployment_assignment(code: str, label: str) -> ManualDeploymentAssignment:
    """Starts a manual deployment assignment in status draft."""
    return ManualDeploymentAssignment(
        code=code,
        label=label,
        column="",
        attributes={},
        retries=0,
        status=ManualDeploymentAssignmentStatus.DRAFT,
    )


class ManualDeploymentAssignmentRule(Protocol):
    """A rule a manual deployment assignment must pass. Check returns its problems, or none."""

    def check(self, item: ManualDeploymentAssignment) -> list[str]: ...


@dataclass
class ManualDeploymentAssignmentRequiredCodeRule:
    message: str

    def check(self, item: ManualDeploymentAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualDeploymentAssignmentLabelLengthRule:
    max_length: int

    def check(self, item: ManualDeploymentAssignment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDeploymentAssignmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualDeploymentAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class ManualDeploymentAssignmentRequiredColumnRule:
    message: str

    def check(self, item: ManualDeploymentAssignment) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualDeploymentAssignmentValidator:
    """Runs every rule of a manual deployment assignment."""

    rules: list[ManualDeploymentAssignmentRule]

    def validate(self, item: ManualDeploymentAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualDeploymentAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualDeploymentAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_deployment_assignment_validator() -> ManualDeploymentAssignmentValidator:
    return ManualDeploymentAssignmentValidator(
        rules=[ManualDeploymentAssignmentRequiredCodeRule(message="manual deployment assignment needs this field"), ManualDeploymentAssignmentLabelLengthRule(max_length=3600), ManualDeploymentAssignmentAllowedCodeRule(allowed=["primary"]), ManualDeploymentAssignmentRequiredColumnRule(message="manual deployment assignment needs a value")],
    )


class ManualDeploymentAssignmentStore(Protocol):
    """Keeps manual deployment assignments by code."""

    def find(self, code: str) -> ManualDeploymentAssignment | None: ...

    def save(self, item: ManualDeploymentAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualDeploymentAssignment]: ...


@dataclass
class MemoryManualDeploymentAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualDeploymentAssignment]
    order: list[str]

    def find(self, code: str) -> ManualDeploymentAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualDeploymentAssignment) -> None:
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

    def list(self) -> list[ManualDeploymentAssignment]:
        out: list[ManualDeploymentAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_deployment_assignment_store() -> ManualDeploymentAssignmentStore:
    return MemoryManualDeploymentAssignmentStore(items={}, order=[])


@dataclass
class CachedManualDeploymentAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualDeploymentAssignmentStore
    entries: dict[str, ManualDeploymentAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualDeploymentAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualDeploymentAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualDeploymentAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualDeploymentAssignment]:
        return self.inner.list()


def new_cached_manual_deployment_assignment_store(
    inner: MemoryManualDeploymentAssignmentStore,
    ttl: int,
    clock: Clock,
) -> ManualDeploymentAssignmentStore:
    return CachedManualDeploymentAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualDeploymentAssignmentQuery:
    """Selects manual deployment assignments. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualDeploymentAssignment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualDeploymentAssignment]) -> list[ManualDeploymentAssignment]:
        matched: list[ManualDeploymentAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_deployment_assignments(
    store: ManualDeploymentAssignmentStore,
    query: ManualDeploymentAssignmentQuery,
) -> list[ManualDeploymentAssignment]:
    return query.apply(store.list())


class ManualDeploymentAssignmentFactor(Protocol):
    """One step of the manual deployment assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualDeploymentAssignment, value: float) -> float: ...


@dataclass
class CapManualDeploymentAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualDeploymentAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentManualDeploymentAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualDeploymentAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualDeploymentAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualDeploymentAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualDeploymentAssignmentEngine:
    """Runs the manual deployment assignment steps in order and keeps a trace of each."""

    steps: list[ManualDeploymentAssignmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualDeploymentAssignment) -> float:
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

    def evaluate_all(self, items: list[ManualDeploymentAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_deployment_assignment_engine() -> ManualDeploymentAssignmentEngine:
    return ManualDeploymentAssignmentEngine(
        steps=[CapManualDeploymentAssignmentAdjuster(cap=12260.0), PercentManualDeploymentAssignmentAdjuster(percent=-19.6), MinimumManualDeploymentAssignmentAdjuster(minimum=35.1)],
        trace=[],
        floor=1.5,
        ceiling=76188.9,
    )


@dataclass
class ManualDeploymentAssignmentView:
    """How screens and exports show a manual deployment assignment."""

    code: str
    label_text: str
    column: str
    retries_text: str
    status_label: str


def to_manual_deployment_assignment_view(item: ManualDeploymentAssignment) -> ManualDeploymentAssignmentView:
    return ManualDeploymentAssignmentView(
        code=item.code,
        label_text=item.label,
        column=item.column,
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_manual_deployment_assignment_views(
    items: list[ManualDeploymentAssignment],
) -> list[ManualDeploymentAssignmentView]:
    views: list[ManualDeploymentAssignmentView] = []
    for item in items:
        views.append(to_manual_deployment_assignment_view(item))
    return views


def sum_manual_deployment_assignment_view(view: ManualDeploymentAssignmentView) -> float:
    parsed_retries = int(view.retries_text)
    return float(parsed_retries)


@dataclass
class ManualDeploymentAssignmentReport:
    """Totals of manual deployment assignments by label."""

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


def build_manual_deployment_assignment_report(
    title: str,
    items: list[ManualDeploymentAssignment],
    clock: Clock,
) -> ManualDeploymentAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualDeploymentAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualDeploymentAssignmentCoordinator:
    """Moves manual deployment assignments through their life cycle and keeps a journal of what it did."""

    store: ManualDeploymentAssignmentStore
    validator: ManualDeploymentAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: ManualDeploymentAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual deployment assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualDeploymentAssignmentStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual deployment assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualDeploymentAssignmentStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual deployment assignment {code} not found")
        result = self.engine.price(item)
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


def new_manual_deployment_assignment_coordinator(
    store: ManualDeploymentAssignmentStore,
    clock: Clock,
) -> ManualDeploymentAssignmentCoordinator:
    return ManualDeploymentAssignmentCoordinator(
        store=store,
        validator=default_manual_deployment_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_deployment_assignment_engine(),
    )


def manual_deployment_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def probe_manual_deployment_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-deployment-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_manual_shadow_reviews_for_assignment(items: list[ManualShadowReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_manual_deployment_assignments_from_review(
    items: list[ManualShadowReview],
) -> list[ManualDeploymentAssignment]:
    out: list[ManualDeploymentAssignment] = []
    for item in items:
        derived = new_manual_deployment_assignment(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_manual_deployment_assignment(item: ManualDeploymentAssignment) -> str:
    return normalize_manual_shadow_record_code(item.code)
