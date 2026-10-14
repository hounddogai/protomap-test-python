"""Tag policy templates: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TagPolicyTemplateStatus(StrEnum):
    """Where a tag policy template is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TagPolicyTemplate:
    """A tag policy template. Its code is unique within a tenant."""

    code: str
    title: str
    created_at: int
    freshness_hours: int
    dataset_id: str
    grace_days: int
    feature_name: str
    label: str
    rate: float
    quantity: int
    status: TagPolicyTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyTemplateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyTemplateStatus) -> bool:
        match self.status:
            case TagPolicyTemplateStatus.IDLE:
                return next_ == TagPolicyTemplateStatus.WARMING or next_ == TagPolicyTemplateStatus.STOPPED
            case TagPolicyTemplateStatus.WARMING:
                match next_:
                    case TagPolicyTemplateStatus.STOPPED:
                        return True
                return False
            case TagPolicyTemplateStatus.READY:
                return next_ == TagPolicyTemplateStatus.DRAINING or next_ == TagPolicyTemplateStatus.STOPPED
            case TagPolicyTemplateStatus.DRAINING:
                return next_ == TagPolicyTemplateStatus.STOPPED
        return False

    def move_to(self, next_: TagPolicyTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_value(self) -> float:
        return round(self.rate * float(self.quantity), 2)

    def copy(self) -> TagPolicyTemplate:
        return TagPolicyTemplate(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            freshness_hours=self.freshness_hours,
            dataset_id=self.dataset_id,
            grace_days=self.grace_days,
            feature_name=self.feature_name,
            label=self.label,
            rate=self.rate,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tag_policy_template(code: str, title: str) -> TagPolicyTemplate:
    """Starts a tag policy template in status idle."""
    return TagPolicyTemplate(
        code=code,
        title=title,
        created_at=0,
        freshness_hours=0,
        dataset_id="",
        grace_days=0,
        feature_name="",
        label="",
        rate=0.0,
        quantity=0,
        status=TagPolicyTemplateStatus.IDLE,
    )


class TagPolicyTemplateRule(Protocol):
    """A rule a tag policy template must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyTemplate) -> list[str]: ...


@dataclass
class TagPolicyTemplateRequiredCodeRule:
    message: str

    def check(self, item: TagPolicyTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyTemplateFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyTemplate) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class TagPolicyTemplateRequiredFeatureNameRule:
    message: str

    def check(self, item: TagPolicyTemplate) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyTemplateRequiredDatasetIdRule:
    message: str

    def check(self, item: TagPolicyTemplate) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyTemplateRequiredTitleRule:
    message: str

    def check(self, item: TagPolicyTemplate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyTemplateFeatureNameLengthRule:
    max_length: int

    def check(self, item: TagPolicyTemplate) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyTemplateValidator:
    """Runs every rule of a tag policy template."""

    rules: list[TagPolicyTemplateRule]

    def validate(self, item: TagPolicyTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TagPolicyTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_template_validator() -> TagPolicyTemplateValidator:
    return TagPolicyTemplateValidator(
        rules=[TagPolicyTemplateRequiredCodeRule(message="tag policy template needs an entry"), TagPolicyTemplateFreshnessHoursRangeRule(min=16, max=120), TagPolicyTemplateRequiredFeatureNameRule(message="tag policy template needs a value"), TagPolicyTemplateRequiredDatasetIdRule(message="tag policy template needs this field"), TagPolicyTemplateRequiredTitleRule(message="tag policy template needs an entry"), TagPolicyTemplateFeatureNameLengthRule(max_length=255)],
    )


class TagPolicyTemplateStore(Protocol):
    """Keeps tag policy templates by code."""

    def find(self, code: str) -> TagPolicyTemplate | None: ...

    def save(self, item: TagPolicyTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyTemplate]: ...


@dataclass
class MemoryTagPolicyTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyTemplate]
    order: list[str]

    def find(self, code: str) -> TagPolicyTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyTemplate) -> None:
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

    def list(self) -> list[TagPolicyTemplate]:
        out: list[TagPolicyTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_template_store() -> TagPolicyTemplateStore:
    return MemoryTagPolicyTemplateStore(items={}, order=[])


@dataclass
class CachedTagPolicyTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyTemplateStore
    entries: dict[str, TagPolicyTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyTemplate]:
        return self.inner.list()


def new_cached_tag_policy_template_store(
    inner: MemoryTagPolicyTemplateStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyTemplateStore:
    return CachedTagPolicyTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyTemplateQuery:
    """Selects tag policy templates. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyTemplate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyTemplate]) -> list[TagPolicyTemplate]:
        matched: list[TagPolicyTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_templates(
    store: TagPolicyTemplateStore,
    query: TagPolicyTemplateQuery,
) -> list[TagPolicyTemplate]:
    return query.apply(store.list())


class TagPolicyTemplateFactor(Protocol):
    """One step of the tag policy template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyTemplate, value: float) -> float: ...


@dataclass
class RoundingTagPolicyTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TagPolicyTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumTagPolicyTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TagPolicyTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentTagPolicyTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TagPolicyTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTagPolicyTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TagPolicyTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleTagPolicyTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TagPolicyTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedTagPolicyTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TagPolicyTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TagPolicyTemplateEngine:
    """Runs the tag policy template steps in order and keeps a trace of each."""

    steps: list[TagPolicyTemplateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TagPolicyTemplate) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[TagPolicyTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tag_policy_template_engine(flags: Registry) -> TagPolicyTemplateEngine:
    return TagPolicyTemplateEngine(
        steps=[RoundingTagPolicyTemplateAdjuster(step=5.0), MinimumTagPolicyTemplateAdjuster(minimum=12.0), PercentTagPolicyTemplateAdjuster(percent=-18.9), TieredTagPolicyTemplateAdjuster(bounds=[2603.0, 5779.0, 8405.0, 9081.0], rates=[1.06, 0.97, 1.14, 0.98]), TitleTagPolicyTemplateAdjuster(factors={"retail": 1.18}), FlaggedTagPolicyTemplateAdjuster(flags=flags, flag="tag-policy-template-tiered", percent=3.0)],
        trace=[],
        floor=0.1,
        ceiling=24494.7,
    )


@dataclass
class TagPolicyTemplateView:
    """How screens and exports show a tag policy template."""

    code_text: str
    title: str
    created_at: str
    freshness_hours: str
    dataset_id: str
    grace_days: str
    feature_name_text: str
    label_text: str
    rate_text: str
    quantity_text: str
    status_label: str


def to_tag_policy_template_view(item: TagPolicyTemplate) -> TagPolicyTemplateView:
    return TagPolicyTemplateView(
        code_text=truncate(item.code, 40),
        title=item.title,
        created_at=str(item.created_at),
        freshness_hours=str(item.freshness_hours),
        dataset_id=item.dataset_id,
        grace_days=str(item.grace_days),
        feature_name_text=item.feature_name,
        label_text=item.label,
        rate_text=format(item.rate, ".2f"),
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_template_views(items: list[TagPolicyTemplate]) -> list[TagPolicyTemplateView]:
    views: list[TagPolicyTemplateView] = []
    for item in items:
        views.append(to_tag_policy_template_view(item))
    return views


def sum_tag_policy_template_view(view: TagPolicyTemplateView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_created_at) + float(parsed_freshness_hours) + float(parsed_grace_days)


@dataclass
class TagPolicyTemplateReport:
    """Totals of tag policy templates by title."""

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


def build_tag_policy_template_report(
    title: str,
    items: list[TagPolicyTemplate],
    clock: Clock,
) -> TagPolicyTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return TagPolicyTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TagPolicyTemplateDesk:
    """Moves tag policy templates through their life cycle and keeps a journal of what it did."""

    store: TagPolicyTemplateStore
    validator: TagPolicyTemplateValidator
    clock: Clock
    journal: list[str]
    engine: TagPolicyTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy template {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicyTemplateStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicyTemplateStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy template {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tag_policy_template_desk(
    store: TagPolicyTemplateStore,
    clock: Clock,
    flags: Registry,
) -> TagPolicyTemplateDesk:
    return TagPolicyTemplateDesk(
        store=store,
        validator=default_tag_policy_template_validator(),
        clock=clock,
        journal=[],
        engine=default_tag_policy_template_engine(flags),
    )


def tag_policy_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tag_policy_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24711.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24711.0:
            break
        spent += amount
        accepted += 1
    return accepted
