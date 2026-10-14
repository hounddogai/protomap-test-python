"""Cursor milestones: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.audit.cursor_metric import normalize_cursor_metric_code
from acme_data.domains.ingestion.cursor.audit.global_cursor_audit import GlobalCursorAudit
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CursorMilestoneStatus(StrEnum):
    """Where a cursor milestone is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CursorMilestone:
    """One cursor milestone, with what the planners need to act on it."""

    code: str
    title: str
    revision: int
    active: bool
    row_count: int
    sequence: int
    category: str
    discount: float
    region: str
    job_id: str
    score: float
    status: CursorMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorMilestoneStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CursorMilestoneStatus) -> bool:
        match self.status:
            case CursorMilestoneStatus.CREATED:
                match next_:
                    case CursorMilestoneStatus.VALIDATED:
                        return True
                return False
            case CursorMilestoneStatus.VALIDATED:
                match next_:
                    case CursorMilestoneStatus.RETIRED:
                        return True
                return False
            case CursorMilestoneStatus.PUBLISHED:
                return next_ == CursorMilestoneStatus.RETIRED
        return False

    def move_to(self, next_: CursorMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'cursor milestone'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.sequence) + float(self.row_count), 2)

    def copy(self) -> CursorMilestone:
        return CursorMilestone(
            code=self.code,
            title=self.title,
            revision=self.revision,
            active=self.active,
            row_count=self.row_count,
            sequence=self.sequence,
            category=self.category,
            discount=self.discount,
            region=self.region,
            job_id=self.job_id,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_cursor_milestone(code: str, title: str) -> CursorMilestone:
    """Starts a cursor milestone in status created."""
    return CursorMilestone(
        code=code,
        title=title,
        revision=0,
        active=False,
        row_count=0,
        sequence=0,
        category="",
        discount=0.0,
        region="",
        job_id="",
        score=0.0,
        status=CursorMilestoneStatus.CREATED,
    )


class CursorMilestoneRule(Protocol):
    """A rule a cursor milestone must pass. Check returns its problems, or none."""

    def check(self, item: CursorMilestone) -> list[str]: ...


@dataclass
class CursorMilestoneRevisionRangeRule:
    min: int
    max: int

    def check(self, item: CursorMilestone) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: CursorMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorMilestoneRowCountRangeRule:
    min: int
    max: int

    def check(self, item: CursorMilestone) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorMilestoneDiscountRangeRule:
    min: float
    max: float

    def check(self, item: CursorMilestone) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class CursorMilestoneRegionLengthRule:
    max_length: int

    def check(self, item: CursorMilestone) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorMilestoneRequiredTitleRule:
    message: str

    def check(self, item: CursorMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorMilestoneValidator:
    """Runs every rule of a cursor milestone."""

    rules: list[CursorMilestoneRule]

    def validate(self, item: CursorMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_milestone_validator() -> CursorMilestoneValidator:
    return CursorMilestoneValidator(
        rules=[CursorMilestoneRevisionRangeRule(min=255, max=1000), CursorMilestoneTitleLengthRule(max_length=255), CursorMilestoneRowCountRangeRule(min=1000, max=3600), CursorMilestoneDiscountRangeRule(min=0.4, max=445.1), CursorMilestoneRegionLengthRule(max_length=86400), CursorMilestoneRequiredTitleRule(message="cursor milestone needs a value")],
    )


class CursorMilestoneStore(Protocol):
    """Keeps cursor milestones by code."""

    def find(self, code: str) -> CursorMilestone | None: ...

    def save(self, item: CursorMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorMilestone]: ...


@dataclass
class MemoryCursorMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorMilestone]
    order: list[str]

    def find(self, code: str) -> CursorMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorMilestone) -> None:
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

    def list(self) -> list[CursorMilestone]:
        out: list[CursorMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_milestone_store() -> CursorMilestoneStore:
    return MemoryCursorMilestoneStore(items={}, order=[])


@dataclass
class CachedCursorMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorMilestoneStore
    entries: dict[str, CursorMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorMilestone]:
        return self.inner.list()


def new_cached_cursor_milestone_store(
    inner: MemoryCursorMilestoneStore,
    ttl: int,
    clock: Clock,
) -> CursorMilestoneStore:
    return CachedCursorMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorMilestoneQuery:
    """Selects cursor milestones. Empty fields match all."""

    category: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: CursorMilestone) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorMilestone]) -> list[CursorMilestone]:
        matched: list[CursorMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_milestones(store: CursorMilestoneStore, query: CursorMilestoneQuery) -> list[CursorMilestone]:
    return query.apply(store.list())


class CursorMilestoneModifier(Protocol):
    """One step of the cursor milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorMilestone, value: float) -> float: ...


@dataclass
class TieredCursorMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CursorMilestoneDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: CursorMilestone, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class RoundingCursorMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CursorMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapCursorMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CursorMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CursorMilestoneEngine:
    """Runs the cursor milestone steps in order and keeps a trace of each."""

    steps: list[CursorMilestoneModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CursorMilestone) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[CursorMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cursor_milestone_engine() -> CursorMilestoneEngine:
    return CursorMilestoneEngine(
        steps=[TieredCursorMilestoneAdjuster(bounds=[2517.0, 6161.0, 8651.0], rates=[0.95, 1.04, 0.95]), CursorMilestoneDiscountOffsetAdjuster(weight=1.79), RoundingCursorMilestoneAdjuster(step=1.0), CapCursorMilestoneAdjuster(cap=30367.0)],
        trace=[],
        floor=1.5,
        ceiling=71825.8,
    )


@dataclass
class CursorMilestoneReport:
    """Totals of cursor milestones by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_cursor_milestone_report(title: str, items: list[CursorMilestone], clock: Clock) -> CursorMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return CursorMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CursorMilestoneDesk:
    """Moves cursor milestones through their life cycle and keeps a journal of what it did."""

    store: CursorMilestoneStore
    validator: CursorMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: CursorMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(CursorMilestoneStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CursorMilestoneStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor milestone {code} not found")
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


def new_cursor_milestone_desk(store: CursorMilestoneStore, clock: Clock) -> CursorMilestoneDesk:
    return CursorMilestoneDesk(
        store=store,
        validator=default_cursor_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_cursor_milestone_engine(),
    )


def classify_cursor_milestone(score: float) -> str:
    """Names the band a cursor milestone score falls in."""
    if score < 15.9:
        return "ok"
    if score < 27.5:
        return "critical"
    if score < 69.0:
        return "minimal"
    if score < 79.4:
        return "low"
    return "high"


def merge_cursor_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_cursor_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_global_cursor_audits_for_milestone(items: list[GlobalCursorAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_cursor_milestones_from_audit(items: list[GlobalCursorAudit]) -> list[CursorMilestone]:
    out: list[CursorMilestone] = []
    for item in items:
        derived = new_cursor_milestone(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def derive_cursor_milestone(item: CursorMilestone) -> str:
    return normalize_cursor_metric_code(item.code)
