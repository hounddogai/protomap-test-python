"""Fallback expectation templates: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.tiered_run_checkpoint.tiered_check_run_checkpoint import (
    TieredCheckRunCheckpoint,
    tiered_check_run_checkpoint_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackExpectationTemplateStatus(StrEnum):
    """Where a fallback expectation template is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackExpectationTemplate:
    """The record of a fallback expectation template and its current status."""

    code: str
    title: str
    job_id: str
    discount: float
    batch_size: int
    notes: str
    status: FallbackExpectationTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackExpectationTemplateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackExpectationTemplateStatus) -> bool:
        match self.status:
            case FallbackExpectationTemplateStatus.DRAFT:
                match next_:
                    case FallbackExpectationTemplateStatus.ACTIVE:
                        return True
                return False
            case FallbackExpectationTemplateStatus.PENDING:
                return next_ == FallbackExpectationTemplateStatus.SUSPENDED or next_ == FallbackExpectationTemplateStatus.CLOSED
            case FallbackExpectationTemplateStatus.ACTIVE:
                return next_ == FallbackExpectationTemplateStatus.SUSPENDED or next_ == FallbackExpectationTemplateStatus.CLOSED
            case FallbackExpectationTemplateStatus.SUSPENDED:
                return next_ == FallbackExpectationTemplateStatus.CLOSED
        return False

    def move_to(self, next_: FallbackExpectationTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback expectation template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback expectation template'} {self.code}"

    def net_load(self) -> float:
        return round(self.discount - float(self.batch_size), 2)

    def copy(self) -> FallbackExpectationTemplate:
        return FallbackExpectationTemplate(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            discount=self.discount,
            batch_size=self.batch_size,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_expectation_template(code: str, title: str) -> FallbackExpectationTemplate:
    """Starts a fallback expectation template in status draft."""
    return FallbackExpectationTemplate(
        code=code,
        title=title,
        job_id="",
        discount=0.0,
        batch_size=0,
        notes="",
        status=FallbackExpectationTemplateStatus.DRAFT,
    )


class FallbackExpectationTemplateRule(Protocol):
    """A rule a fallback expectation template must pass. Check returns its problems, or none."""

    def check(self, item: FallbackExpectationTemplate) -> list[str]: ...


@dataclass
class FallbackExpectationTemplateCodeLengthRule:
    max_length: int

    def check(self, item: FallbackExpectationTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackExpectationTemplateBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: FallbackExpectationTemplate) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackExpectationTemplateCodePrefixRule:
    prefix: str

    def check(self, item: FallbackExpectationTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackExpectationTemplateRequiredTitleRule:
    message: str

    def check(self, item: FallbackExpectationTemplate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackExpectationTemplateRequiredJobIdRule:
    message: str

    def check(self, item: FallbackExpectationTemplate) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackExpectationTemplateRequiredCodeRule:
    message: str

    def check(self, item: FallbackExpectationTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackExpectationTemplateValidator:
    """Runs every rule of a fallback expectation template."""

    rules: list[FallbackExpectationTemplateRule]

    def validate(self, item: FallbackExpectationTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackExpectationTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackExpectationTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_expectation_template_validator() -> FallbackExpectationTemplateValidator:
    return FallbackExpectationTemplateValidator(
        rules=[FallbackExpectationTemplateCodeLengthRule(max_length=255), FallbackExpectationTemplateBatchSizeRangeRule(min=80, max=1000), FallbackExpectationTemplateCodePrefixRule(prefix="Q"), FallbackExpectationTemplateRequiredTitleRule(message="fallback expectation template needs this field"), FallbackExpectationTemplateRequiredJobIdRule(message="fallback expectation template needs this field"), FallbackExpectationTemplateRequiredCodeRule(message="fallback expectation template needs an entry")],
    )


class FallbackExpectationTemplateStore(Protocol):
    """Keeps fallback expectation templates by code."""

    def find(self, code: str) -> FallbackExpectationTemplate | None: ...

    def save(self, item: FallbackExpectationTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackExpectationTemplate]: ...


@dataclass
class MemoryFallbackExpectationTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackExpectationTemplate]
    order: list[str]

    def find(self, code: str) -> FallbackExpectationTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackExpectationTemplate) -> None:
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

    def list(self) -> list[FallbackExpectationTemplate]:
        out: list[FallbackExpectationTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_expectation_template_store() -> FallbackExpectationTemplateStore:
    return MemoryFallbackExpectationTemplateStore(items={}, order=[])


@dataclass
class CachedFallbackExpectationTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackExpectationTemplateStore
    entries: dict[str, FallbackExpectationTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackExpectationTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackExpectationTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackExpectationTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackExpectationTemplate]:
        return self.inner.list()


def new_cached_fallback_expectation_template_store(
    inner: MemoryFallbackExpectationTemplateStore,
    ttl: int,
    clock: Clock,
) -> FallbackExpectationTemplateStore:
    return CachedFallbackExpectationTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackExpectationTemplateQuery:
    """Selects fallback expectation templates. Empty fields match all."""

    title: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackExpectationTemplate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackExpectationTemplate]) -> list[FallbackExpectationTemplate]:
        matched: list[FallbackExpectationTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_expectation_templates(
    store: FallbackExpectationTemplateStore,
    query: FallbackExpectationTemplateQuery,
) -> list[FallbackExpectationTemplate]:
    return query.apply(store.list())


class FallbackExpectationTemplateAdjuster(Protocol):
    """One step of the fallback expectation template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackExpectationTemplate, value: float) -> float: ...


@dataclass
class TitleFallbackExpectationTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: FallbackExpectationTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumFallbackExpectationTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackExpectationTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredFallbackExpectationTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackExpectationTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapFallbackExpectationTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackExpectationTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackExpectationTemplateEngine:
    """Runs the fallback expectation template steps in order and keeps a trace of each."""

    steps: list[FallbackExpectationTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackExpectationTemplate) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[FallbackExpectationTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_expectation_template_engine() -> FallbackExpectationTemplateEngine:
    return FallbackExpectationTemplateEngine(
        steps=[TitleFallbackExpectationTemplateAdjuster(factors={"retail": 1.09, "north": 0.73, "south": 1.33}), MinimumFallbackExpectationTemplateAdjuster(minimum=24.6), TieredFallbackExpectationTemplateAdjuster(bounds=[2517.0, 2557.0], rates=[1.15, 1.15]), CapFallbackExpectationTemplateAdjuster(cap=42423.0)],
        trace=[],
        floor=0.5,
        ceiling=31021.7,
    )


@dataclass
class FallbackExpectationTemplateView:
    """How screens and exports show a fallback expectation template."""

    code: str
    title: str
    job_id: str
    discount: str
    batch_size: str
    notes: str
    status_label: str


def to_fallback_expectation_template_view(item: FallbackExpectationTemplate) -> FallbackExpectationTemplateView:
    return FallbackExpectationTemplateView(
        code=truncate(item.code, 40),
        title=item.title,
        job_id=truncate(item.job_id, 120),
        discount=format(item.discount, ".2f"),
        batch_size=str(item.batch_size),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_expectation_template_views(
    items: list[FallbackExpectationTemplate],
) -> list[FallbackExpectationTemplateView]:
    views: list[FallbackExpectationTemplateView] = []
    for item in items:
        views.append(to_fallback_expectation_template_view(item))
    return views


def sum_fallback_expectation_template_view(view: FallbackExpectationTemplateView) -> float:
    parsed_discount = float(view.discount)
    parsed_batch_size = int(view.batch_size)
    return parsed_discount + float(parsed_batch_size)


@dataclass
class FallbackExpectationTemplateReport:
    """Totals of fallback expectation templates by title."""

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


def build_fallback_expectation_template_report(
    title: str,
    items: list[FallbackExpectationTemplate],
    clock: Clock,
) -> FallbackExpectationTemplateReport:
    groups: dict[str, list[FallbackExpectationTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackExpectationTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return FallbackExpectationTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackExpectationTemplateDesk:
    """Moves fallback expectation templates through their life cycle and keeps a journal of what it did."""

    store: FallbackExpectationTemplateStore
    validator: FallbackExpectationTemplateValidator
    clock: Clock
    journal: list[str]
    engine: FallbackExpectationTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback expectation template {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackExpectationTemplateStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback expectation template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackExpectationTemplateStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback expectation template {code} not found")
        result = self.engine.evaluate(item)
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


def new_fallback_expectation_template_desk(
    store: FallbackExpectationTemplateStore,
    clock: Clock,
) -> FallbackExpectationTemplateDesk:
    return FallbackExpectationTemplateDesk(
        store=store,
        validator=default_fallback_expectation_template_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_expectation_template_engine(),
    )


def probe_fallback_expectation_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-expectation-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_fallback_expectation_template_code(code: str) -> str:
    """Puts a fallback expectation template code in its canonical FET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FET-"):
        return clean
    return f"FET-{clean.replace(' ', '-')}"


def merge_fallback_expectation_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_fallback_expectation_template(score: float) -> str:
    """Names the band a fallback expectation template score falls in."""
    if score < 14.8:
        return "minimal"
    if score < 23.4:
        return "low"
    if score < 72.1:
        return "elevated"
    if score < 92.5:
        return "critical"
    return "ok"


def summarize_tiered_check_run_checkpoints_for_template(items: list[TieredCheckRunCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_fallback_expectation_templates_from_checkpoint(
    items: list[TieredCheckRunCheckpoint],
) -> list[FallbackExpectationTemplate]:
    out: list[FallbackExpectationTemplate] = []
    for item in items:
        derived = new_fallback_expectation_template(item.code + "-next", item.label())
        out.append(derived)
    return out


def merge_fallback_expectation_template(item: FallbackExpectationTemplate) -> str:
    return tiered_check_run_checkpoint_bucket(item.net_load())
