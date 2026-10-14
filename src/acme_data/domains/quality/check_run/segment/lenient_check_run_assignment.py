"""Lenient check run assignments: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.run_policy.fallback_check_run_reservation import (
    normalize_fallback_check_run_reservation_code,
)
from acme_data.domains.quality.check_run.run_policy.primary_check_run_preference import PrimaryCheckRunPreference
from acme_data.domains.quality.quarantine.metric.adaptive_quarantine_checkpoint import (
    adaptive_quarantine_checkpoint_bucket,
)
from acme_data.domains.quality.quarantine.metric.regional_quarantine_variance import RegionalQuarantineVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientCheckRunAssignmentStatus(StrEnum):
    """Where a lenient check run assignment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientCheckRunAssignment:
    """One lenient check run assignment, with what the planners need to act on it."""

    code: str
    name: str
    title: str
    attempts: int
    job_id: str
    summary: str
    sample_rate: float
    contact_email: str
    archived: bool
    currency: str
    status: LenientCheckRunAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientCheckRunAssignmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientCheckRunAssignmentStatus) -> bool:
        match self.status:
            case LenientCheckRunAssignmentStatus.CREATED:
                return next_ == LenientCheckRunAssignmentStatus.PUBLISHED or next_ == LenientCheckRunAssignmentStatus.RETIRED
            case LenientCheckRunAssignmentStatus.VALIDATED:
                return next_ == LenientCheckRunAssignmentStatus.RETIRED
            case LenientCheckRunAssignmentStatus.PUBLISHED:
                match next_:
                    case LenientCheckRunAssignmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientCheckRunAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient check run assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient check run assignment'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.sample_rate - float(self.attempts), 2)

    def copy(self) -> LenientCheckRunAssignment:
        return LenientCheckRunAssignment(
            code=self.code,
            name=self.name,
            title=self.title,
            attempts=self.attempts,
            job_id=self.job_id,
            summary=self.summary,
            sample_rate=self.sample_rate,
            contact_email=self.contact_email,
            archived=self.archived,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_check_run_assignment(code: str, name: str) -> LenientCheckRunAssignment:
    """Starts a lenient check run assignment in status created."""
    return LenientCheckRunAssignment(
        code=code,
        name=name,
        title="",
        attempts=0,
        job_id="",
        summary="",
        sample_rate=0.0,
        contact_email="",
        archived=False,
        currency="",
        status=LenientCheckRunAssignmentStatus.CREATED,
    )


class LenientCheckRunAssignmentRule(Protocol):
    """A rule a lenient check run assignment must pass. Check returns its problems, or none."""

    def check(self, item: LenientCheckRunAssignment) -> list[str]: ...


@dataclass
class LenientCheckRunAssignmentRequiredJobIdRule:
    message: str

    def check(self, item: LenientCheckRunAssignment) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCheckRunAssignmentArchivedGuardRule:
    limit: int

    def check(self, item: LenientCheckRunAssignment) -> list[str]:
        if item.archived and item.attempts > self.limit:
            return [f"attempts {item.attempts} exceeds {self.limit} while archived"]
        return []


@dataclass
class LenientCheckRunAssignmentSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: LenientCheckRunAssignment) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class LenientCheckRunAssignmentRequiredNameRule:
    message: str

    def check(self, item: LenientCheckRunAssignment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCheckRunAssignmentJobIdLengthRule:
    max_length: int

    def check(self, item: LenientCheckRunAssignment) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientCheckRunAssignmentValidator:
    """Runs every rule of a lenient check run assignment."""

    rules: list[LenientCheckRunAssignmentRule]

    def validate(self, item: LenientCheckRunAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientCheckRunAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientCheckRunAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_check_run_assignment_validator() -> LenientCheckRunAssignmentValidator:
    return LenientCheckRunAssignmentValidator(
        rules=[LenientCheckRunAssignmentRequiredJobIdRule(message="lenient check run assignment needs this field"), LenientCheckRunAssignmentArchivedGuardRule(limit=3600), LenientCheckRunAssignmentSampleRateRangeRule(min=2.6, max=166.7), LenientCheckRunAssignmentRequiredNameRule(message="lenient check run assignment needs an entry"), LenientCheckRunAssignmentJobIdLengthRule(max_length=1000)],
    )


class LenientCheckRunAssignmentStore(Protocol):
    """Keeps lenient check run assignments by code."""

    def find(self, code: str) -> LenientCheckRunAssignment | None: ...

    def save(self, item: LenientCheckRunAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientCheckRunAssignment]: ...


@dataclass
class MemoryLenientCheckRunAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientCheckRunAssignment]
    order: list[str]

    def find(self, code: str) -> LenientCheckRunAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientCheckRunAssignment) -> None:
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

    def list(self) -> list[LenientCheckRunAssignment]:
        out: list[LenientCheckRunAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_check_run_assignment_store() -> LenientCheckRunAssignmentStore:
    return MemoryLenientCheckRunAssignmentStore(items={}, order=[])


@dataclass
class CachedLenientCheckRunAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientCheckRunAssignmentStore
    entries: dict[str, LenientCheckRunAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientCheckRunAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientCheckRunAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientCheckRunAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientCheckRunAssignment]:
        return self.inner.list()


def new_cached_lenient_check_run_assignment_store(
    inner: MemoryLenientCheckRunAssignmentStore,
    ttl: int,
    clock: Clock,
) -> LenientCheckRunAssignmentStore:
    return CachedLenientCheckRunAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientCheckRunAssignmentQuery:
    """Selects lenient check run assignments. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientCheckRunAssignment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientCheckRunAssignment]) -> list[LenientCheckRunAssignment]:
        matched: list[LenientCheckRunAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_check_run_assignments(
    store: LenientCheckRunAssignmentStore,
    query: LenientCheckRunAssignmentQuery,
) -> list[LenientCheckRunAssignment]:
    return query.apply(store.list())


class LenientCheckRunAssignmentAdjuster(Protocol):
    """One step of the lenient check run assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientCheckRunAssignment, value: float) -> float: ...


@dataclass
class RoundingLenientCheckRunAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientCheckRunAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLenientCheckRunAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientCheckRunAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameLenientCheckRunAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LenientCheckRunAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredLenientCheckRunAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientCheckRunAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentLenientCheckRunAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientCheckRunAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientCheckRunAssignmentEngine:
    """Runs the lenient check run assignment steps in order and keeps a trace of each."""

    steps: list[LenientCheckRunAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientCheckRunAssignment) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[LenientCheckRunAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_check_run_assignment_engine() -> LenientCheckRunAssignmentEngine:
    return LenientCheckRunAssignmentEngine(
        steps=[RoundingLenientCheckRunAssignmentAdjuster(step=0.25), MinimumLenientCheckRunAssignmentAdjuster(minimum=49.3), NameLenientCheckRunAssignmentAdjuster(factors={"retail": 1.02, "online": 1.39}), TieredLenientCheckRunAssignmentAdjuster(bounds=[621.0, 2803.0, 9383.0], rates=[1.04, 0.94, 1.09]), PercentLenientCheckRunAssignmentAdjuster(percent=-23.2)],
        trace=[],
        floor=3.6,
        ceiling=61599.8,
    )


@dataclass
class LenientCheckRunAssignmentView:
    """How screens and exports show a lenient check run assignment."""

    code: str
    name: str
    title_text: str
    attempts: str
    job_id: str
    summary: str
    sample_rate: str
    contact_email_text: str
    archived_text: str
    currency: str
    status_label: str


def to_lenient_check_run_assignment_view(item: LenientCheckRunAssignment) -> LenientCheckRunAssignmentView:
    return LenientCheckRunAssignmentView(
        code=item.code,
        name=item.name,
        title_text=truncate(item.title, 80),
        attempts=str(item.attempts),
        job_id=truncate(item.job_id, 64),
        summary=item.summary,
        sample_rate=format(item.sample_rate, ".2f"),
        contact_email_text=truncate(item.contact_email, 40),
        archived_text=f"{item.archived}",
        currency=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_check_run_assignment_views(
    items: list[LenientCheckRunAssignment],
) -> list[LenientCheckRunAssignmentView]:
    views: list[LenientCheckRunAssignmentView] = []
    for item in items:
        views.append(to_lenient_check_run_assignment_view(item))
    return views


def sum_lenient_check_run_assignment_view(view: LenientCheckRunAssignmentView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_attempts) + parsed_sample_rate


@dataclass
class LenientCheckRunAssignmentReport:
    """Totals of lenient check run assignments by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_lenient_check_run_assignment_report(
    title: str,
    items: list[LenientCheckRunAssignment],
    clock: Clock,
) -> LenientCheckRunAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return LenientCheckRunAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientCheckRunAssignmentDesk:
    """Moves lenient check run assignments through their life cycle and keeps a journal of what it did."""

    store: LenientCheckRunAssignmentStore
    validator: LenientCheckRunAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: LenientCheckRunAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient check run assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientCheckRunAssignmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient check run assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientCheckRunAssignmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient check run assignment {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_lenient_check_run_assignment_desk(
    store: LenientCheckRunAssignmentStore,
    clock: Clock,
) -> LenientCheckRunAssignmentDesk:
    return LenientCheckRunAssignmentDesk(
        store=store,
        validator=default_lenient_check_run_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_check_run_assignment_engine(),
    )


def classify_lenient_check_run_assignment(score: float) -> str:
    """Names the band a lenient check run assignment score falls in."""
    if score < 17.7:
        return "medium"
    if score < 17.8:
        return "elevated"
    if score < 40.5:
        return "minimal"
    if score < 48.0:
        return "low"
    return "high"


def lenient_check_run_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2939.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2939.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_check_run_assignment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def lenient_check_run_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_regional_quarantine_variances_for_assignment(
    items: list[RegionalQuarantineVariance],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_lenient_check_run_assignments_from_variance(
    items: list[RegionalQuarantineVariance],
) -> list[LenientCheckRunAssignment]:
    out: list[LenientCheckRunAssignment] = []
    for item in items:
        derived = new_lenient_check_run_assignment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def classify_lenient_check_run_assignment_extra(item: LenientCheckRunAssignment) -> str:
    return adaptive_quarantine_checkpoint_bucket(item.projected_volume())


def summarize_primary_check_run_preferences_for_assignment(
    items: list[PrimaryCheckRunPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_lenient_check_run_assignments_from_preference(
    items: list[PrimaryCheckRunPreference],
) -> list[LenientCheckRunAssignment]:
    out: list[LenientCheckRunAssignment] = []
    for item in items:
        derived = new_lenient_check_run_assignment(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def allocate_lenient_check_run_assignment(item: LenientCheckRunAssignment) -> str:
    return normalize_fallback_check_run_reservation_code(item.code)
