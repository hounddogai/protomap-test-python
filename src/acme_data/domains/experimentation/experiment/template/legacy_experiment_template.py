"""Legacy experiment templates: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyExperimentTemplateStatus(StrEnum):
    """Where a legacy experiment template is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyExperimentTemplate:
    """A legacy experiment template as the experiment team keeps it."""

    code: str
    title: str
    expires_at: int
    limit: int
    job_id: str
    segment: str
    pinned: bool
    amount: float
    category: str
    status: LegacyExperimentTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyExperimentTemplateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyExperimentTemplateStatus) -> bool:
        match self.status:
            case LegacyExperimentTemplateStatus.OPEN:
                return next_ == LegacyExperimentTemplateStatus.RESOLVED or next_ == LegacyExperimentTemplateStatus.ARCHIVED
            case LegacyExperimentTemplateStatus.IN_REVIEW:
                match next_:
                    case LegacyExperimentTemplateStatus.REOPENED:
                        return True
                return False
            case LegacyExperimentTemplateStatus.RESOLVED:
                match next_:
                    case LegacyExperimentTemplateStatus.ARCHIVED:
                        return True
                return False
            case LegacyExperimentTemplateStatus.REOPENED:
                match next_:
                    case LegacyExperimentTemplateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyExperimentTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy experiment template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'legacy experiment template'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.limit) * float(self.expires_at), 2)

    def copy(self) -> LegacyExperimentTemplate:
        return LegacyExperimentTemplate(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            limit=self.limit,
            job_id=self.job_id,
            segment=self.segment,
            pinned=self.pinned,
            amount=self.amount,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_legacy_experiment_template(code: str, title: str) -> LegacyExperimentTemplate:
    """Starts a legacy experiment template in status open."""
    return LegacyExperimentTemplate(
        code=code,
        title=title,
        expires_at=0,
        limit=0,
        job_id="",
        segment="",
        pinned=False,
        amount=0.0,
        category="",
        status=LegacyExperimentTemplateStatus.OPEN,
    )


class LegacyExperimentTemplateRule(Protocol):
    """A rule a legacy experiment template must pass. Check returns its problems, or none."""

    def check(self, item: LegacyExperimentTemplate) -> list[str]: ...


@dataclass
class LegacyExperimentTemplateLimitRangeRule:
    min: int
    max: int

    def check(self, item: LegacyExperimentTemplate) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyExperimentTemplateTitleLengthRule:
    max_length: int

    def check(self, item: LegacyExperimentTemplate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyExperimentTemplateCodePrefixRule:
    prefix: str

    def check(self, item: LegacyExperimentTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyExperimentTemplatePinnedGuardRule:
    limit: int

    def check(self, item: LegacyExperimentTemplate) -> list[str]:
        if item.pinned and item.expires_at > self.limit:
            return [f"expires at {item.expires_at} exceeds {self.limit} while pinned"]
        return []


@dataclass
class LegacyExperimentTemplateValidator:
    """Runs every rule of a legacy experiment template."""

    rules: list[LegacyExperimentTemplateRule]

    def validate(self, item: LegacyExperimentTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyExperimentTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyExperimentTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_experiment_template_validator() -> LegacyExperimentTemplateValidator:
    return LegacyExperimentTemplateValidator(
        rules=[LegacyExperimentTemplateLimitRangeRule(min=16, max=64), LegacyExperimentTemplateTitleLengthRule(max_length=64), LegacyExperimentTemplateCodePrefixRule(prefix="Q"), LegacyExperimentTemplatePinnedGuardRule(limit=32)],
    )


class LegacyExperimentTemplateStore(Protocol):
    """Keeps legacy experiment templates by code."""

    def find(self, code: str) -> LegacyExperimentTemplate | None: ...

    def save(self, item: LegacyExperimentTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyExperimentTemplate]: ...


@dataclass
class MemoryLegacyExperimentTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyExperimentTemplate]
    order: list[str]

    def find(self, code: str) -> LegacyExperimentTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyExperimentTemplate) -> None:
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

    def list(self) -> list[LegacyExperimentTemplate]:
        out: list[LegacyExperimentTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_experiment_template_store() -> LegacyExperimentTemplateStore:
    return MemoryLegacyExperimentTemplateStore(items={}, order=[])


@dataclass
class CachedLegacyExperimentTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyExperimentTemplateStore
    entries: dict[str, LegacyExperimentTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyExperimentTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyExperimentTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyExperimentTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyExperimentTemplate]:
        return self.inner.list()


def new_cached_legacy_experiment_template_store(
    inner: MemoryLegacyExperimentTemplateStore,
    ttl: int,
    clock: Clock,
) -> LegacyExperimentTemplateStore:
    return CachedLegacyExperimentTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyExperimentTemplateQuery:
    """Selects legacy experiment templates. Empty fields match all."""

    segment: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyExperimentTemplate) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyExperimentTemplate]) -> list[LegacyExperimentTemplate]:
        matched: list[LegacyExperimentTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_experiment_templates(
    store: LegacyExperimentTemplateStore,
    query: LegacyExperimentTemplateQuery,
) -> list[LegacyExperimentTemplate]:
    return query.apply(store.list())


class LegacyExperimentTemplateModifier(Protocol):
    """One step of the legacy experiment template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyExperimentTemplate, value: float) -> float: ...


@dataclass
class FlaggedLegacyExperimentTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyExperimentTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentLegacyExperimentTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyExperimentTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyExperimentTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyExperimentTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyExperimentTemplateEngine:
    """Runs the legacy experiment template steps in order and keeps a trace of each."""

    steps: list[LegacyExperimentTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyExperimentTemplate) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyExperimentTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_experiment_template_engine(flags: Registry) -> LegacyExperimentTemplateEngine:
    return LegacyExperimentTemplateEngine(
        steps=[FlaggedLegacyExperimentTemplateAdjuster(flags=flags, flag="legacy-experiment-template-strict", percent=-7.8), PercentLegacyExperimentTemplateAdjuster(percent=-1.2), CapLegacyExperimentTemplateAdjuster(cap=41014.0)],
        trace=[],
        floor=4.8,
        ceiling=85160.1,
    )


@dataclass
class LegacyExperimentTemplateReport:
    """Totals of legacy experiment templates by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_legacy_experiment_template_report(
    title: str,
    items: list[LegacyExperimentTemplate],
    clock: Clock,
) -> LegacyExperimentTemplateReport:
    groups: dict[str, list[LegacyExperimentTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyExperimentTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return LegacyExperimentTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyExperimentTemplateWorkflow:
    """Moves legacy experiment templates through their life cycle and keeps a journal of what it did."""

    store: LegacyExperimentTemplateStore
    validator: LegacyExperimentTemplateValidator
    clock: Clock
    journal: list[str]
    engine: LegacyExperimentTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy experiment template {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyExperimentTemplateStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy experiment template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyExperimentTemplateStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy experiment template {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_experiment_template_workflow(
    store: LegacyExperimentTemplateStore,
    clock: Clock,
    flags: Registry,
) -> LegacyExperimentTemplateWorkflow:
    return LegacyExperimentTemplateWorkflow(
        store=store,
        validator=default_legacy_experiment_template_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_experiment_template_engine(flags),
    )


def legacy_experiment_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def normalize_legacy_experiment_template_code(code: str) -> str:
    """Puts a legacy experiment template code in its canonical LET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LET-"):
        return clean
    return f"LET-{clean.replace(' ', '-')}"


def merge_legacy_experiment_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_legacy_experiment_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-experiment-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
