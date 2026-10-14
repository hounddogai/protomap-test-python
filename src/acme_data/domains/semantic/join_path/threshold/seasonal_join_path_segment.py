"""Seasonal join path segments: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalJoinPathSegmentStatus(StrEnum):
    """Where a seasonal join path segment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalJoinPathSegment:
    """One seasonal join path segment, with what the planners need to act on it."""

    code: str
    name: str
    approved: bool
    attempts: int
    schema_version: int
    retries: int
    budget: float
    tags: list[str]
    owner_id: str
    accuracy: float
    locale: str
    status: SeasonalJoinPathSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalJoinPathSegmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalJoinPathSegmentStatus) -> bool:
        match self.status:
            case SeasonalJoinPathSegmentStatus.CREATED:
                return next_ == SeasonalJoinPathSegmentStatus.PUBLISHED or next_ == SeasonalJoinPathSegmentStatus.RETIRED
            case SeasonalJoinPathSegmentStatus.VALIDATED:
                return next_ == SeasonalJoinPathSegmentStatus.PUBLISHED or next_ == SeasonalJoinPathSegmentStatus.RETIRED
            case SeasonalJoinPathSegmentStatus.PUBLISHED:
                match next_:
                    case SeasonalJoinPathSegmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalJoinPathSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal join path segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_volume(self) -> float:
        return round(float(self.retries) * float(self.attempts), 2)

    def copy(self) -> SeasonalJoinPathSegment:
        return SeasonalJoinPathSegment(
            code=self.code,
            name=self.name,
            approved=self.approved,
            attempts=self.attempts,
            schema_version=self.schema_version,
            retries=self.retries,
            budget=self.budget,
            tags=self.tags,
            owner_id=self.owner_id,
            accuracy=self.accuracy,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_seasonal_join_path_segment(code: str, name: str) -> SeasonalJoinPathSegment:
    """Starts a seasonal join path segment in status created."""
    return SeasonalJoinPathSegment(
        code=code,
        name=name,
        approved=False,
        attempts=0,
        schema_version=0,
        retries=0,
        budget=0.0,
        tags=[],
        owner_id="",
        accuracy=0.0,
        locale="",
        status=SeasonalJoinPathSegmentStatus.CREATED,
    )


class SeasonalJoinPathSegmentRule(Protocol):
    """A rule a seasonal join path segment must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalJoinPathSegment) -> list[str]: ...


@dataclass
class SeasonalJoinPathSegmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: SeasonalJoinPathSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class SeasonalJoinPathSegmentBudgetRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalJoinPathSegment) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class SeasonalJoinPathSegmentRequiredNameRule:
    message: str

    def check(self, item: SeasonalJoinPathSegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalJoinPathSegmentRetriesRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalJoinPathSegment) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalJoinPathSegmentTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: SeasonalJoinPathSegment) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class SeasonalJoinPathSegmentValidator:
    """Runs every rule of a seasonal join path segment."""

    rules: list[SeasonalJoinPathSegmentRule]

    def validate(self, item: SeasonalJoinPathSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalJoinPathSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalJoinPathSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_join_path_segment_validator() -> SeasonalJoinPathSegmentValidator:
    return SeasonalJoinPathSegmentValidator(
        rules=[SeasonalJoinPathSegmentAllowedNameRule(allowed=["capped", "adaptive", "legacy"]), SeasonalJoinPathSegmentBudgetRangeRule(min=3.9, max=2035.4), SeasonalJoinPathSegmentRequiredNameRule(message="seasonal join path segment needs an entry"), SeasonalJoinPathSegmentRetriesRangeRule(min=80, max=255), SeasonalJoinPathSegmentTagsLimitRule(max_count=32, banned=[])],
    )


class SeasonalJoinPathSegmentStore(Protocol):
    """Keeps seasonal join path segments by code."""

    def find(self, code: str) -> SeasonalJoinPathSegment | None: ...

    def save(self, item: SeasonalJoinPathSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalJoinPathSegment]: ...


@dataclass
class MemorySeasonalJoinPathSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalJoinPathSegment]
    order: list[str]

    def find(self, code: str) -> SeasonalJoinPathSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalJoinPathSegment) -> None:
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

    def list(self) -> list[SeasonalJoinPathSegment]:
        out: list[SeasonalJoinPathSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_join_path_segment_store() -> SeasonalJoinPathSegmentStore:
    return MemorySeasonalJoinPathSegmentStore(items={}, order=[])


@dataclass
class CachedSeasonalJoinPathSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalJoinPathSegmentStore
    entries: dict[str, SeasonalJoinPathSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalJoinPathSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalJoinPathSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalJoinPathSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalJoinPathSegment]:
        return self.inner.list()


def new_cached_seasonal_join_path_segment_store(
    inner: MemorySeasonalJoinPathSegmentStore,
    ttl: int,
    clock: Clock,
) -> SeasonalJoinPathSegmentStore:
    return CachedSeasonalJoinPathSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalJoinPathSegmentQuery:
    """Selects seasonal join path segments. Empty fields match all."""

    locale: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalJoinPathSegment) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalJoinPathSegment]) -> list[SeasonalJoinPathSegment]:
        matched: list[SeasonalJoinPathSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_join_path_segments(
    store: SeasonalJoinPathSegmentStore,
    query: SeasonalJoinPathSegmentQuery,
) -> list[SeasonalJoinPathSegment]:
    return query.apply(store.list())


class SeasonalJoinPathSegmentFactor(Protocol):
    """One step of the seasonal join path segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalJoinPathSegment, value: float) -> float: ...


@dataclass
class CapSeasonalJoinPathSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalJoinPathSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalJoinPathSegmentAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: SeasonalJoinPathSegment, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class MinimumSeasonalJoinPathSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalJoinPathSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalJoinPathSegmentEngine:
    """Runs the seasonal join path segment steps in order and keeps a trace of each."""

    steps: list[SeasonalJoinPathSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalJoinPathSegment) -> float:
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

    def evaluate_all(self, items: list[SeasonalJoinPathSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_join_path_segment_engine() -> SeasonalJoinPathSegmentEngine:
    return SeasonalJoinPathSegmentEngine(
        steps=[CapSeasonalJoinPathSegmentAdjuster(cap=45606.0), SeasonalJoinPathSegmentAccuracyOffsetAdjuster(weight=0.9), MinimumSeasonalJoinPathSegmentAdjuster(minimum=13.2)],
        trace=[],
        floor=1.5,
        ceiling=79178.8,
    )


@dataclass
class SeasonalJoinPathSegmentView:
    """How screens and exports show a seasonal join path segment."""

    code: str
    name: str
    approved_text: str
    attempts: str
    schema_version_text: str
    retries_text: str
    budget_text: str
    owner_id: str
    accuracy_text: str
    locale_text: str
    status_label: str


def to_seasonal_join_path_segment_view(item: SeasonalJoinPathSegment) -> SeasonalJoinPathSegmentView:
    return SeasonalJoinPathSegmentView(
        code=item.code,
        name=truncate(item.name, 80),
        approved_text=f"{item.approved}",
        attempts=str(item.attempts),
        schema_version_text=str(item.schema_version),
        retries_text=str(item.retries),
        budget_text=format(item.budget, ".2f"),
        owner_id=item.owner_id,
        accuracy_text=format(item.accuracy, ".2f"),
        locale_text=truncate(item.locale, 120),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_join_path_segment_views(items: list[SeasonalJoinPathSegment]) -> list[SeasonalJoinPathSegmentView]:
    views: list[SeasonalJoinPathSegmentView] = []
    for item in items:
        views.append(to_seasonal_join_path_segment_view(item))
    return views


def sum_seasonal_join_path_segment_view(view: SeasonalJoinPathSegmentView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_schema_version = int(view.schema_version_text)
    parsed_retries = int(view.retries_text)
    return float(parsed_attempts) + float(parsed_schema_version) + float(parsed_retries)


@dataclass
class SeasonalJoinPathSegmentReport:
    """Totals of seasonal join path segments by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_seasonal_join_path_segment_report(
    title: str,
    items: list[SeasonalJoinPathSegment],
    clock: Clock,
) -> SeasonalJoinPathSegmentReport:
    groups: dict[str, list[SeasonalJoinPathSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalJoinPathSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return SeasonalJoinPathSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalJoinPathSegmentWorkflow:
    """Moves seasonal join path segments through their life cycle and keeps a journal of what it did."""

    store: SeasonalJoinPathSegmentStore
    validator: SeasonalJoinPathSegmentValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalJoinPathSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal join path segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalJoinPathSegmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal join path segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalJoinPathSegmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal join path segment {code} not found")
        result = self.engine.evaluate(item)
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


def new_seasonal_join_path_segment_workflow(
    store: SeasonalJoinPathSegmentStore,
    clock: Clock,
) -> SeasonalJoinPathSegmentWorkflow:
    return SeasonalJoinPathSegmentWorkflow(
        store=store,
        validator=default_seasonal_join_path_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_join_path_segment_engine(),
    )


def seasonal_join_path_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def merge_seasonal_join_path_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_join_path_segment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_seasonal_join_path_segment(score: float) -> str:
    """Names the band a seasonal join path segment score falls in."""
    if score < 1.1:
        return "elevated"
    if score < 39.2:
        return "low"
    return "high"
