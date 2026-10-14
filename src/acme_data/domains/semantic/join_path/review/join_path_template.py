"""Join path templates: the record, its validation rules, stores, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.threshold.measure_proposal import MeasureProposal
from acme_data.domains.semantic.measure.threshold.measure_summary import measure_summary_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class JoinPathTemplateStatus(StrEnum):
    """Where a join path template is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class JoinPathTemplate:
    """A join path template as the join path team keeps it."""

    code: str
    name: str
    owner_id: str
    drift: float
    checksum: str
    status: JoinPathTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathTemplateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: JoinPathTemplateStatus) -> bool:
        match self.status:
            case JoinPathTemplateStatus.REQUESTED:
                match next_:
                    case JoinPathTemplateStatus.GRANTED | JoinPathTemplateStatus.REVOKED:
                        return True
                return False
            case JoinPathTemplateStatus.GRANTED:
                return next_ == JoinPathTemplateStatus.REVOKED
            case JoinPathTemplateStatus.REVOKED:
                return next_ == JoinPathTemplateStatus.EXPIRED
        return False

    def move_to(self, next_: JoinPathTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return self.drift

    def copy(self) -> JoinPathTemplate:
        return JoinPathTemplate(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            drift=self.drift,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_join_path_template(code: str, name: str) -> JoinPathTemplate:
    """Starts a join path template in status requested."""
    return JoinPathTemplate(
        code=code,
        name=name,
        owner_id="",
        drift=0.0,
        checksum="",
        status=JoinPathTemplateStatus.REQUESTED,
    )


class JoinPathTemplateRule(Protocol):
    """A rule a join path template must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathTemplate) -> list[str]: ...


@dataclass
class JoinPathTemplateCodePrefixRule:
    prefix: str

    def check(self, item: JoinPathTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class JoinPathTemplateRequiredChecksumRule:
    message: str

    def check(self, item: JoinPathTemplate) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathTemplateCodeLengthRule:
    max_length: int

    def check(self, item: JoinPathTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathTemplateNameLengthRule:
    max_length: int

    def check(self, item: JoinPathTemplate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathTemplateValidator:
    """Runs every rule of a join path template."""

    rules: list[JoinPathTemplateRule]

    def validate(self, item: JoinPathTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: JoinPathTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_template_validator() -> JoinPathTemplateValidator:
    return JoinPathTemplateValidator(
        rules=[JoinPathTemplateCodePrefixRule(prefix="REF"), JoinPathTemplateRequiredChecksumRule(message="join path template needs an entry"), JoinPathTemplateCodeLengthRule(max_length=16), JoinPathTemplateNameLengthRule(max_length=64)],
    )


class JoinPathTemplateStore(Protocol):
    """Keeps join path templates by code."""

    def find(self, code: str) -> JoinPathTemplate | None: ...

    def save(self, item: JoinPathTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathTemplate]: ...


@dataclass
class MemoryJoinPathTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathTemplate]
    order: list[str]

    def find(self, code: str) -> JoinPathTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathTemplate) -> None:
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

    def list(self) -> list[JoinPathTemplate]:
        out: list[JoinPathTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_template_store() -> JoinPathTemplateStore:
    return MemoryJoinPathTemplateStore(items={}, order=[])


@dataclass
class CachedJoinPathTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathTemplateStore
    entries: dict[str, JoinPathTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathTemplate]:
        return self.inner.list()


def new_cached_join_path_template_store(
    inner: MemoryJoinPathTemplateStore,
    ttl: int,
    clock: Clock,
) -> JoinPathTemplateStore:
    return CachedJoinPathTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathTemplateQuery:
    """Selects join path templates. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathTemplate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathTemplate]) -> list[JoinPathTemplate]:
        matched: list[JoinPathTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_templates(store: JoinPathTemplateStore, query: JoinPathTemplateQuery) -> list[JoinPathTemplate]:
    return query.apply(store.list())


class JoinPathTemplateModifier(Protocol):
    """One step of the join path template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathTemplate, value: float) -> float: ...


@dataclass
class FlaggedJoinPathTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: JoinPathTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredJoinPathTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: JoinPathTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumJoinPathTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: JoinPathTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapJoinPathTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: JoinPathTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentJoinPathTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: JoinPathTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class JoinPathTemplateEngine:
    """Runs the join path template steps in order and keeps a trace of each."""

    steps: list[JoinPathTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: JoinPathTemplate) -> float:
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

    def evaluate_all(self, items: list[JoinPathTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_join_path_template_engine(flags: Registry) -> JoinPathTemplateEngine:
    return JoinPathTemplateEngine(
        steps=[FlaggedJoinPathTemplateAdjuster(flags=flags, flag="join-path-template-primary", percent=-4.2), TieredJoinPathTemplateAdjuster(bounds=[2438.0, 4195.0], rates=[0.96, 0.84]), MinimumJoinPathTemplateAdjuster(minimum=40.6), CapJoinPathTemplateAdjuster(cap=44829.0), PercentJoinPathTemplateAdjuster(percent=-24.2)],
        trace=[],
        floor=2.3,
        ceiling=64552.0,
    )


@dataclass
class JoinPathTemplateReport:
    """Totals of join path templates by name."""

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


def build_join_path_template_report(
    title: str,
    items: list[JoinPathTemplate],
    clock: Clock,
) -> JoinPathTemplateReport:
    groups: dict[str, list[JoinPathTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[JoinPathTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return JoinPathTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def join_path_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def classify_join_path_template(score: float) -> str:
    """Names the band a join path template score falls in."""
    if score < 27.0:
        return "critical"
    if score < 40.5:
        return "high"
    if score < 71.8:
        return "minimal"
    if score < 76.0:
        return "watch"
    return "ok"


def join_path_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56946.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56946.0:
            break
        spent += amount
        accepted += 1
    return accepted


def join_path_template_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_measure_proposals_for_template(items: list[MeasureProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_join_path_templates_from_proposal(items: list[MeasureProposal]) -> list[JoinPathTemplate]:
    out: list[JoinPathTemplate] = []
    for item in items:
        derived = new_join_path_template(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_join_path_template(item: JoinPathTemplate) -> float:
    return measure_summary_weight(3, True)
