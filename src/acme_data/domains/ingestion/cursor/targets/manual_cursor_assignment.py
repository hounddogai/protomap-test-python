"""Manual cursor assignments: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ManualCursorAssignmentStatus(StrEnum):
    """Where a manual cursor assignment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ManualCursorAssignment:
    """The record of a manual cursor assignment and its current status."""

    code: str
    title: str
    freshness_hours: int
    capacity: int
    owner_team: str
    job_id: str
    pinned: bool
    status: ManualCursorAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualCursorAssignmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ManualCursorAssignmentStatus) -> bool:
        match self.status:
            case ManualCursorAssignmentStatus.CREATED:
                return next_ == ManualCursorAssignmentStatus.VALIDATED or next_ == ManualCursorAssignmentStatus.PUBLISHED
            case ManualCursorAssignmentStatus.VALIDATED:
                return next_ == ManualCursorAssignmentStatus.RETIRED
            case ManualCursorAssignmentStatus.PUBLISHED:
                match next_:
                    case ManualCursorAssignmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualCursorAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual cursor assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual cursor assignment'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.freshness_hours) + float(self.capacity), 2)

    def copy(self) -> ManualCursorAssignment:
        return ManualCursorAssignment(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            capacity=self.capacity,
            owner_team=self.owner_team,
            job_id=self.job_id,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_manual_cursor_assignment(code: str, title: str) -> ManualCursorAssignment:
    """Starts a manual cursor assignment in status created."""
    return ManualCursorAssignment(
        code=code,
        title=title,
        freshness_hours=0,
        capacity=0,
        owner_team="",
        job_id="",
        pinned=False,
        status=ManualCursorAssignmentStatus.CREATED,
    )


class ManualCursorAssignmentRule(Protocol):
    """A rule a manual cursor assignment must pass. Check returns its problems, or none."""

    def check(self, item: ManualCursorAssignment) -> list[str]: ...


@dataclass
class ManualCursorAssignmentPinnedGuardRule:
    limit: int

    def check(self, item: ManualCursorAssignment) -> list[str]:
        if item.pinned and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ManualCursorAssignmentOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ManualCursorAssignment) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualCursorAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: ManualCursorAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualCursorAssignmentRequiredJobIdRule:
    message: str

    def check(self, item: ManualCursorAssignment) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualCursorAssignmentFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ManualCursorAssignment) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class ManualCursorAssignmentTitleLengthRule:
    max_length: int

    def check(self, item: ManualCursorAssignment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualCursorAssignmentValidator:
    """Runs every rule of a manual cursor assignment."""

    rules: list[ManualCursorAssignmentRule]

    def validate(self, item: ManualCursorAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualCursorAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualCursorAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_cursor_assignment_validator() -> ManualCursorAssignmentValidator:
    return ManualCursorAssignmentValidator(
        rules=[ManualCursorAssignmentPinnedGuardRule(limit=255), ManualCursorAssignmentOwnerTeamLengthRule(max_length=255), ManualCursorAssignmentCodePrefixRule(prefix="REF"), ManualCursorAssignmentRequiredJobIdRule(message="manual cursor assignment needs an entry"), ManualCursorAssignmentFreshnessHoursRangeRule(min=16, max=3600), ManualCursorAssignmentTitleLengthRule(max_length=255)],
    )


class ManualCursorAssignmentStore(Protocol):
    """Keeps manual cursor assignments by code."""

    def find(self, code: str) -> ManualCursorAssignment | None: ...

    def save(self, item: ManualCursorAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualCursorAssignment]: ...


@dataclass
class MemoryManualCursorAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualCursorAssignment]
    order: list[str]

    def find(self, code: str) -> ManualCursorAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualCursorAssignment) -> None:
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

    def list(self) -> list[ManualCursorAssignment]:
        out: list[ManualCursorAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_cursor_assignment_store() -> ManualCursorAssignmentStore:
    return MemoryManualCursorAssignmentStore(items={}, order=[])


@dataclass
class CachedManualCursorAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualCursorAssignmentStore
    entries: dict[str, ManualCursorAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualCursorAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualCursorAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualCursorAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualCursorAssignment]:
        return self.inner.list()


def new_cached_manual_cursor_assignment_store(
    inner: MemoryManualCursorAssignmentStore,
    ttl: int,
    clock: Clock,
) -> ManualCursorAssignmentStore:
    return CachedManualCursorAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualCursorAssignmentQuery:
    """Selects manual cursor assignments. Empty fields match all."""

    owner_team: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualCursorAssignment) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualCursorAssignment]) -> list[ManualCursorAssignment]:
        matched: list[ManualCursorAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_cursor_assignments(
    store: ManualCursorAssignmentStore,
    query: ManualCursorAssignmentQuery,
) -> list[ManualCursorAssignment]:
    return query.apply(store.list())


class ManualCursorAssignmentStep(Protocol):
    """One step of the manual cursor assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualCursorAssignment, value: float) -> float: ...


@dataclass
class ManualCursorAssignmentCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: ManualCursorAssignment, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class OwnerTeamManualCursorAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ManualCursorAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingManualCursorAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualCursorAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredManualCursorAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualCursorAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentManualCursorAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualCursorAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualCursorAssignmentEngine:
    """Runs the manual cursor assignment steps in order and keeps a trace of each."""

    steps: list[ManualCursorAssignmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualCursorAssignment) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualCursorAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_cursor_assignment_engine() -> ManualCursorAssignmentEngine:
    return ManualCursorAssignmentEngine(
        steps=[ManualCursorAssignmentCapacityOffsetAdjuster(weight=0.1), OwnerTeamManualCursorAssignmentAdjuster(factors={"north": 1.39, "online": 1.07, "east": 0.7}), RoundingManualCursorAssignmentAdjuster(step=5.0), TieredManualCursorAssignmentAdjuster(bounds=[188.0, 2448.0, 4196.0, 7861.0], rates=[1.08, 0.92, 1.16, 0.98]), PercentManualCursorAssignmentAdjuster(percent=18.6)],
        trace=[],
        floor=1.7,
        ceiling=25498.1,
    )


@dataclass
class ManualCursorAssignmentView:
    """How screens and exports show a manual cursor assignment."""

    code_text: str
    title: str
    freshness_hours: str
    capacity: str
    owner_team: str
    job_id: str
    pinned_text: str
    status_label: str


def to_manual_cursor_assignment_view(item: ManualCursorAssignment) -> ManualCursorAssignmentView:
    return ManualCursorAssignmentView(
        code_text=truncate(item.code, 120),
        title=item.title,
        freshness_hours=str(item.freshness_hours),
        capacity=str(item.capacity),
        owner_team=truncate(item.owner_team, 120),
        job_id=truncate(item.job_id, 120),
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_manual_cursor_assignment_views(items: list[ManualCursorAssignment]) -> list[ManualCursorAssignmentView]:
    views: list[ManualCursorAssignmentView] = []
    for item in items:
        views.append(to_manual_cursor_assignment_view(item))
    return views


def sum_manual_cursor_assignment_view(view: ManualCursorAssignmentView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_capacity = int(view.capacity)
    return float(parsed_freshness_hours) + float(parsed_capacity)


def manual_cursor_assignment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_manual_cursor_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-cursor-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_manual_cursor_assignment_code(code: str) -> str:
    """Puts a manual cursor assignment code in its canonical MCA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MCA-"):
        return clean
    return f"MCA-{clean.replace(' ', '-')}"
