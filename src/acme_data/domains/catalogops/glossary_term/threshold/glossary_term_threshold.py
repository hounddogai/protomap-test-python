"""Glossary term thresholds: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.group.global_tag_policy_group import (
    GlobalTagPolicyGroup,
    normalize_global_tag_policy_group_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlossaryTermThresholdStatus(StrEnum):
    """Where a glossary term threshold is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlossaryTermThreshold:
    """The record of a glossary term threshold and its current status."""

    code: str
    title: str
    job_id: str
    priority: int
    region: str
    cost: float
    notes: str
    category: str
    partition: str
    pinned: bool
    owner_id: str
    status: GlossaryTermThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermThresholdStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermThresholdStatus) -> bool:
        match self.status:
            case GlossaryTermThresholdStatus.CREATED:
                return next_ == GlossaryTermThresholdStatus.PUBLISHED or next_ == GlossaryTermThresholdStatus.RETIRED
            case GlossaryTermThresholdStatus.VALIDATED:
                return next_ == GlossaryTermThresholdStatus.PUBLISHED or next_ == GlossaryTermThresholdStatus.RETIRED
            case GlossaryTermThresholdStatus.PUBLISHED:
                match next_:
                    case GlossaryTermThresholdStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_exposure(self) -> float:
        return round(float(self.priority) * self.cost, 2)

    def copy(self) -> GlossaryTermThreshold:
        return GlossaryTermThreshold(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            priority=self.priority,
            region=self.region,
            cost=self.cost,
            notes=self.notes,
            category=self.category,
            partition=self.partition,
            pinned=self.pinned,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_glossary_term_threshold(code: str, title: str) -> GlossaryTermThreshold:
    """Starts a glossary term threshold in status created."""
    return GlossaryTermThreshold(
        code=code,
        title=title,
        job_id="",
        priority=0,
        region="",
        cost=0.0,
        notes="",
        category="",
        partition="",
        pinned=False,
        owner_id="",
        status=GlossaryTermThresholdStatus.CREATED,
    )


class GlossaryTermThresholdRule(Protocol):
    """A rule a glossary term threshold must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermThreshold) -> list[str]: ...


@dataclass
class GlossaryTermThresholdPriorityRangeRule:
    min: int
    max: int

    def check(self, item: GlossaryTermThreshold) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class GlossaryTermThresholdRequiredTitleRule:
    message: str

    def check(self, item: GlossaryTermThreshold) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermThresholdRequiredRegionRule:
    message: str

    def check(self, item: GlossaryTermThreshold) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermThresholdTitleLengthRule:
    max_length: int

    def check(self, item: GlossaryTermThreshold) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermThresholdRequiredCodeRule:
    message: str

    def check(self, item: GlossaryTermThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermThresholdValidator:
    """Runs every rule of a glossary term threshold."""

    rules: list[GlossaryTermThresholdRule]

    def validate(self, item: GlossaryTermThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_threshold_validator() -> GlossaryTermThresholdValidator:
    return GlossaryTermThresholdValidator(
        rules=[GlossaryTermThresholdPriorityRangeRule(min=32, max=255), GlossaryTermThresholdRequiredTitleRule(message="glossary term threshold needs a value"), GlossaryTermThresholdRequiredRegionRule(message="glossary term threshold needs a value"), GlossaryTermThresholdTitleLengthRule(max_length=32), GlossaryTermThresholdRequiredCodeRule(message="glossary term threshold needs an entry")],
    )


class GlossaryTermThresholdStore(Protocol):
    """Keeps glossary term thresholds by code."""

    def find(self, code: str) -> GlossaryTermThreshold | None: ...

    def save(self, item: GlossaryTermThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermThreshold]: ...


@dataclass
class MemoryGlossaryTermThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermThreshold]
    order: list[str]

    def find(self, code: str) -> GlossaryTermThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermThreshold) -> None:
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

    def list(self) -> list[GlossaryTermThreshold]:
        out: list[GlossaryTermThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_threshold_store() -> GlossaryTermThresholdStore:
    return MemoryGlossaryTermThresholdStore(items={}, order=[])


@dataclass
class CachedGlossaryTermThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermThresholdStore
    entries: dict[str, GlossaryTermThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermThreshold]:
        return self.inner.list()


def new_cached_glossary_term_threshold_store(
    inner: MemoryGlossaryTermThresholdStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermThresholdStore:
    return CachedGlossaryTermThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermThresholdQuery:
    """Selects glossary term thresholds. Empty fields match all."""

    region: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermThreshold) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermThreshold]) -> list[GlossaryTermThreshold]:
        matched: list[GlossaryTermThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_thresholds(
    store: GlossaryTermThresholdStore,
    query: GlossaryTermThresholdQuery,
) -> list[GlossaryTermThreshold]:
    return query.apply(store.list())


class GlossaryTermThresholdStep(Protocol):
    """One step of the glossary term threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermThreshold, value: float) -> float: ...


@dataclass
class FlaggedGlossaryTermThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlossaryTermThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlossaryTermThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlossaryTermThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumGlossaryTermThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlossaryTermThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlossaryTermThresholdEngine:
    """Runs the glossary term threshold steps in order and keeps a trace of each."""

    steps: list[GlossaryTermThresholdStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlossaryTermThreshold) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[GlossaryTermThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_glossary_term_threshold_engine(flags: Registry) -> GlossaryTermThresholdEngine:
    return GlossaryTermThresholdEngine(
        steps=[FlaggedGlossaryTermThresholdAdjuster(flags=flags, flag="glossary-term-threshold-adaptive", percent=-9.2), CapGlossaryTermThresholdAdjuster(cap=40703.0), MinimumGlossaryTermThresholdAdjuster(minimum=4.2)],
        trace=[],
        floor=5.0,
        ceiling=35022.6,
    )


@dataclass
class GlossaryTermThresholdReport:
    """Totals of glossary term thresholds by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_glossary_term_threshold_report(
    title: str,
    items: list[GlossaryTermThreshold],
    clock: Clock,
) -> GlossaryTermThresholdReport:
    groups: dict[str, list[GlossaryTermThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlossaryTermThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return GlossaryTermThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlossaryTermThresholdManager:
    """Moves glossary term thresholds through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermThresholdStore
    validator: GlossaryTermThresholdValidator
    clock: Clock
    journal: list[str]
    engine: GlossaryTermThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermThresholdStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermThresholdStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term threshold {code} not found")
        result = self.engine.run(item)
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


def new_glossary_term_threshold_manager(
    store: GlossaryTermThresholdStore,
    clock: Clock,
    flags: Registry,
) -> GlossaryTermThresholdManager:
    return GlossaryTermThresholdManager(
        store=store,
        validator=default_glossary_term_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_glossary_term_threshold_engine(flags),
    )


def glossary_term_threshold_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_glossary_term_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("glossary-term-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_glossary_term_threshold(score: float) -> str:
    """Names the band a glossary term threshold score falls in."""
    if score < 21.7:
        return "elevated"
    if score < 68.0:
        return "ok"
    if score < 92.9:
        return "medium"
    if score < 96.1:
        return "critical"
    return "high"


def summarize_global_tag_policy_groups_for_threshold(items: list[GlobalTagPolicyGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_glossary_term_thresholds_from_group(items: list[GlobalTagPolicyGroup]) -> list[GlossaryTermThreshold]:
    out: list[GlossaryTermThreshold] = []
    for item in items:
        derived = new_glossary_term_threshold(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_glossary_term_threshold(item: GlossaryTermThreshold) -> str:
    return normalize_global_tag_policy_group_code(item.code)
