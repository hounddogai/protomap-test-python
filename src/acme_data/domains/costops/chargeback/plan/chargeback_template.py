"""Chargeback templates: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.targets.global_idle_cluster_schedule import (
    GlobalIdleClusterSchedule,
    global_idle_cluster_schedule_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ChargebackTemplateStatus(StrEnum):
    """Where a chargeback template is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ChargebackTemplate:
    """The record of a chargeback template and its current status."""

    code: str
    label: str
    budget: float
    name: str
    minimum: float
    active: bool
    watermark: int
    floor_value: float
    batch_size: int
    status: ChargebackTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackTemplateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ChargebackTemplateStatus) -> bool:
        match self.status:
            case ChargebackTemplateStatus.IDLE:
                match next_:
                    case ChargebackTemplateStatus.DRAINING | ChargebackTemplateStatus.STOPPED:
                        return True
                return False
            case ChargebackTemplateStatus.WARMING:
                return next_ == ChargebackTemplateStatus.STOPPED
            case ChargebackTemplateStatus.READY:
                return next_ == ChargebackTemplateStatus.DRAINING or next_ == ChargebackTemplateStatus.STOPPED
            case ChargebackTemplateStatus.DRAINING:
                match next_:
                    case ChargebackTemplateStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ChargebackTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_total(self) -> float:
        return round(float(self.batch_size) + self.floor_value, 2)

    def copy(self) -> ChargebackTemplate:
        return ChargebackTemplate(
            code=self.code,
            label=self.label,
            budget=self.budget,
            name=self.name,
            minimum=self.minimum,
            active=self.active,
            watermark=self.watermark,
            floor_value=self.floor_value,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_chargeback_template(code: str, label: str) -> ChargebackTemplate:
    """Starts a chargeback template in status idle."""
    return ChargebackTemplate(
        code=code,
        label=label,
        budget=0.0,
        name="",
        minimum=0.0,
        active=False,
        watermark=0,
        floor_value=0.0,
        batch_size=0,
        status=ChargebackTemplateStatus.IDLE,
    )


class ChargebackTemplateRule(Protocol):
    """A rule a chargeback template must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackTemplate) -> list[str]: ...


@dataclass
class ChargebackTemplateCodePrefixRule:
    prefix: str

    def check(self, item: ChargebackTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ChargebackTemplateActiveGuardRule:
    limit: float

    def check(self, item: ChargebackTemplate) -> list[str]:
        if item.active and item.budget > self.limit:
            return [f"budget {item.budget} exceeds {self.limit} while active"]
        return []


@dataclass
class ChargebackTemplateRequiredCodeRule:
    message: str

    def check(self, item: ChargebackTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackTemplateBudgetRangeRule:
    min: float
    max: float

    def check(self, item: ChargebackTemplate) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class ChargebackTemplateMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ChargebackTemplate) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ChargebackTemplateRequiredLabelRule:
    message: str

    def check(self, item: ChargebackTemplate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackTemplateValidator:
    """Runs every rule of a chargeback template."""

    rules: list[ChargebackTemplateRule]

    def validate(self, item: ChargebackTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_template_validator() -> ChargebackTemplateValidator:
    return ChargebackTemplateValidator(
        rules=[ChargebackTemplateCodePrefixRule(prefix="REF"), ChargebackTemplateActiveGuardRule(limit=5.8), ChargebackTemplateRequiredCodeRule(message="chargeback template needs a value"), ChargebackTemplateBudgetRangeRule(min=6.7, max=1822.9), ChargebackTemplateMinimumRangeRule(min=9.2, max=632.3), ChargebackTemplateRequiredLabelRule(message="chargeback template needs a value")],
    )


class ChargebackTemplateStore(Protocol):
    """Keeps chargeback templates by code."""

    def find(self, code: str) -> ChargebackTemplate | None: ...

    def save(self, item: ChargebackTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackTemplate]: ...


@dataclass
class MemoryChargebackTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackTemplate]
    order: list[str]

    def find(self, code: str) -> ChargebackTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackTemplate) -> None:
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

    def list(self) -> list[ChargebackTemplate]:
        out: list[ChargebackTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_template_store() -> ChargebackTemplateStore:
    return MemoryChargebackTemplateStore(items={}, order=[])


@dataclass
class CachedChargebackTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackTemplateStore
    entries: dict[str, ChargebackTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackTemplate]:
        return self.inner.list()


def new_cached_chargeback_template_store(
    inner: MemoryChargebackTemplateStore,
    ttl: int,
    clock: Clock,
) -> ChargebackTemplateStore:
    return CachedChargebackTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ChargebackTemplateQuery:
    """Selects chargeback templates. Empty fields match all."""

    label: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackTemplate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackTemplate]) -> list[ChargebackTemplate]:
        matched: list[ChargebackTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_templates(
    store: ChargebackTemplateStore,
    query: ChargebackTemplateQuery,
) -> list[ChargebackTemplate]:
    return query.apply(store.list())


class ChargebackTemplateFactor(Protocol):
    """One step of the chargeback template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackTemplate, value: float) -> float: ...


@dataclass
class MinimumChargebackTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ChargebackTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChargebackTemplateBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: ChargebackTemplate, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class LabelChargebackTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ChargebackTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentChargebackTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ChargebackTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedChargebackTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ChargebackTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChargebackTemplateEngine:
    """Runs the chargeback template steps in order and keeps a trace of each."""

    steps: list[ChargebackTemplateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ChargebackTemplate) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[ChargebackTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_chargeback_template_engine(flags: Registry) -> ChargebackTemplateEngine:
    return ChargebackTemplateEngine(
        steps=[MinimumChargebackTemplateAdjuster(minimum=47.9), ChargebackTemplateBudgetOffsetAdjuster(weight=1.57), LabelChargebackTemplateAdjuster(factors={"online": 1.15, "central": 1.16}), PercentChargebackTemplateAdjuster(percent=-11.3), FlaggedChargebackTemplateAdjuster(flags=flags, flag="chargeback-template-legacy", percent=-2.5)],
        trace=[],
        floor=3.8,
        ceiling=29405.2,
    )


@dataclass
class ChargebackTemplateView:
    """How screens and exports show a chargeback template."""

    code_text: str
    label: str
    budget: str
    name: str
    minimum: str
    active_text: str
    watermark_text: str
    floor_value: str
    batch_size: str
    status_label: str


def to_chargeback_template_view(item: ChargebackTemplate) -> ChargebackTemplateView:
    return ChargebackTemplateView(
        code_text=item.code,
        label=item.label,
        budget=format(item.budget, ".2f"),
        name=item.name,
        minimum=format(item.minimum, ".2f"),
        active_text=f"{item.active}",
        watermark_text=str(item.watermark),
        floor_value=format(item.floor_value, ".2f"),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_template_views(items: list[ChargebackTemplate]) -> list[ChargebackTemplateView]:
    views: list[ChargebackTemplateView] = []
    for item in items:
        views.append(to_chargeback_template_view(item))
    return views


def sum_chargeback_template_view(view: ChargebackTemplateView) -> float:
    parsed_budget = float(view.budget)
    parsed_minimum = float(view.minimum)
    parsed_watermark = int(view.watermark_text)
    return parsed_budget + parsed_minimum + float(parsed_watermark)


@dataclass
class ChargebackTemplateReport:
    """Totals of chargeback templates by label."""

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


def build_chargeback_template_report(
    title: str,
    items: list[ChargebackTemplate],
    clock: Clock,
) -> ChargebackTemplateReport:
    groups: dict[str, list[ChargebackTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ChargebackTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return ChargebackTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ChargebackTemplateWorkflow:
    """Moves chargeback templates through their life cycle and keeps a journal of what it did."""

    store: ChargebackTemplateStore
    validator: ChargebackTemplateValidator
    clock: Clock
    journal: list[str]
    engine: ChargebackTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback template {code} not found")
        self.validator.require_valid(item)
        item.move_to(ChargebackTemplateStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ChargebackTemplateStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback template {code} not found")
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


def new_chargeback_template_workflow(
    store: ChargebackTemplateStore,
    clock: Clock,
    flags: Registry,
) -> ChargebackTemplateWorkflow:
    return ChargebackTemplateWorkflow(
        store=store,
        validator=default_chargeback_template_validator(),
        clock=clock,
        journal=[],
        engine=default_chargeback_template_engine(flags),
    )


def chargeback_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def merge_chargeback_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def chargeback_template_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_global_idle_cluster_schedules_for_template(
    items: list[GlobalIdleClusterSchedule],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_chargeback_templates_from_schedule(items: list[GlobalIdleClusterSchedule]) -> list[ChargebackTemplate]:
    out: list[ChargebackTemplate] = []
    for item in items:
        derived = new_chargeback_template(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_chargeback_template(item: ChargebackTemplate) -> str:
    return global_idle_cluster_schedule_bucket(item.net_total())
