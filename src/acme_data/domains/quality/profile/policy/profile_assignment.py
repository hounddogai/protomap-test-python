"""Profile assignments: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ProfileAssignmentStatus(StrEnum):
    """Where a profile assignment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ProfileAssignment:
    """The record of a profile assignment and its current status."""

    code: str
    title: str
    ratio: float
    external_ref: str
    unit: str
    reviewer: str
    column: str
    summary: str
    attempts: int
    duration_minutes: int
    status: ProfileAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileAssignmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ProfileAssignmentStatus) -> bool:
        match self.status:
            case ProfileAssignmentStatus.PROPOSED:
                match next_:
                    case ProfileAssignmentStatus.REJECTED | ProfileAssignmentStatus.WITHDRAWN:
                        return True
                return False
            case ProfileAssignmentStatus.APPROVED:
                return next_ == ProfileAssignmentStatus.REJECTED
            case ProfileAssignmentStatus.REJECTED:
                match next_:
                    case ProfileAssignmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ProfileAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_volume(self) -> float:
        return round(float(self.attempts) - float(self.duration_minutes), 2)

    def copy(self) -> ProfileAssignment:
        return ProfileAssignment(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            external_ref=self.external_ref,
            unit=self.unit,
            reviewer=self.reviewer,
            column=self.column,
            summary=self.summary,
            attempts=self.attempts,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_profile_assignment(code: str, title: str) -> ProfileAssignment:
    """Starts a profile assignment in status proposed."""
    return ProfileAssignment(
        code=code,
        title=title,
        ratio=0.0,
        external_ref="",
        unit="",
        reviewer="",
        column="",
        summary="",
        attempts=0,
        duration_minutes=0,
        status=ProfileAssignmentStatus.PROPOSED,
    )


class ProfileAssignmentRule(Protocol):
    """A rule a profile assignment must pass. Check returns its problems, or none."""

    def check(self, item: ProfileAssignment) -> list[str]: ...


@dataclass
class ProfileAssignmentAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ProfileAssignment) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class ProfileAssignmentRequiredTitleRule:
    message: str

    def check(self, item: ProfileAssignment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: ProfileAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileAssignmentRatioRangeRule:
    min: float
    max: float

    def check(self, item: ProfileAssignment) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class ProfileAssignmentRequiredUnitRule:
    message: str

    def check(self, item: ProfileAssignment) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileAssignmentValidator:
    """Runs every rule of a profile assignment."""

    rules: list[ProfileAssignmentRule]

    def validate(self, item: ProfileAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ProfileAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_assignment_validator() -> ProfileAssignmentValidator:
    return ProfileAssignmentValidator(
        rules=[ProfileAssignmentAttemptsRangeRule(min=16, max=32), ProfileAssignmentRequiredTitleRule(message="profile assignment needs this field"), ProfileAssignmentCodeLengthRule(max_length=32), ProfileAssignmentRatioRangeRule(min=9.4, max=1280.1), ProfileAssignmentRequiredUnitRule(message="profile assignment needs a value")],
    )


class ProfileAssignmentStore(Protocol):
    """Keeps profile assignments by code."""

    def find(self, code: str) -> ProfileAssignment | None: ...

    def save(self, item: ProfileAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileAssignment]: ...


@dataclass
class MemoryProfileAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileAssignment]
    order: list[str]

    def find(self, code: str) -> ProfileAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileAssignment) -> None:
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

    def list(self) -> list[ProfileAssignment]:
        out: list[ProfileAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_assignment_store() -> ProfileAssignmentStore:
    return MemoryProfileAssignmentStore(items={}, order=[])


@dataclass
class CachedProfileAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileAssignmentStore
    entries: dict[str, ProfileAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileAssignment]:
        return self.inner.list()


def new_cached_profile_assignment_store(
    inner: MemoryProfileAssignmentStore,
    ttl: int,
    clock: Clock,
) -> ProfileAssignmentStore:
    return CachedProfileAssignmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileAssignmentQuery:
    """Selects profile assignments. Empty fields match all."""

    unit: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileAssignment) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileAssignment]) -> list[ProfileAssignment]:
        matched: list[ProfileAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_assignments(
    store: ProfileAssignmentStore,
    query: ProfileAssignmentQuery,
) -> list[ProfileAssignment]:
    return query.apply(store.list())


class ProfileAssignmentStep(Protocol):
    """One step of the profile assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileAssignment, value: float) -> float: ...


@dataclass
class CapProfileAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ProfileAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredProfileAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ProfileAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedProfileAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ProfileAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingProfileAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ProfileAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class UnitProfileAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ProfileAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumProfileAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ProfileAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ProfileAssignmentEngine:
    """Runs the profile assignment steps in order and keeps a trace of each."""

    steps: list[ProfileAssignmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ProfileAssignment) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ProfileAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_profile_assignment_engine(flags: Registry) -> ProfileAssignmentEngine:
    return ProfileAssignmentEngine(
        steps=[CapProfileAssignmentAdjuster(cap=16426.0), TieredProfileAssignmentAdjuster(bounds=[3533.0, 6844.0], rates=[0.82, 0.93]), FlaggedProfileAssignmentAdjuster(flags=flags, flag="profile-assignment-capped", percent=-0.2), RoundingProfileAssignmentAdjuster(step=1.0), UnitProfileAssignmentAdjuster(factors={"central": 0.86, "west": 0.85}), MinimumProfileAssignmentAdjuster(minimum=17.3)],
        trace=[],
        floor=1.9,
        ceiling=98723.2,
    )


@dataclass
class ProfileAssignmentView:
    """How screens and exports show a profile assignment."""

    code: str
    title: str
    ratio_text: str
    external_ref_text: str
    unit: str
    reviewer: str
    column: str
    summary: str
    attempts_text: str
    duration_minutes_text: str
    status_label: str


def to_profile_assignment_view(item: ProfileAssignment) -> ProfileAssignmentView:
    return ProfileAssignmentView(
        code=item.code,
        title=item.title,
        ratio_text=format(item.ratio, ".2f"),
        external_ref_text=item.external_ref,
        unit=item.unit,
        reviewer=item.reviewer,
        column=truncate(item.column, 40),
        summary=item.summary,
        attempts_text=str(item.attempts),
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_profile_assignment_views(items: list[ProfileAssignment]) -> list[ProfileAssignmentView]:
    views: list[ProfileAssignmentView] = []
    for item in items:
        views.append(to_profile_assignment_view(item))
    return views


def sum_profile_assignment_view(view: ProfileAssignmentView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_attempts = int(view.attempts_text)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return parsed_ratio + float(parsed_attempts) + float(parsed_duration_minutes)


@dataclass
class ProfileAssignmentReport:
    """Totals of profile assignments by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_profile_assignment_report(
    title: str,
    items: list[ProfileAssignment],
    clock: Clock,
) -> ProfileAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return ProfileAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ProfileAssignmentWorkflow:
    """Moves profile assignments through their life cycle and keeps a journal of what it did."""

    store: ProfileAssignmentStore
    validator: ProfileAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: ProfileAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfileAssignmentStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfileAssignmentStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile assignment {code} not found")
        result = self.engine.price(item)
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


def new_profile_assignment_workflow(
    store: ProfileAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> ProfileAssignmentWorkflow:
    return ProfileAssignmentWorkflow(
        store=store,
        validator=default_profile_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_profile_assignment_engine(flags),
    )


def normalize_profile_assignment_code(code: str) -> str:
    """Puts a profile assignment code in its canonical PA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PA-"):
        return clean
    return f"PA-{clean.replace(' ', '-')}"


def probe_profile_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
