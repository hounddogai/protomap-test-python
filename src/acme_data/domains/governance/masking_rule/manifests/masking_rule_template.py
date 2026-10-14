"""Masking rule templates: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class MaskingRuleTemplateStatus(StrEnum):
    """Where a masking rule template is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class MaskingRuleTemplate:
    """One masking rule template, with what the planners need to act on it."""

    code: str
    label: str
    job_id: str
    tags: list[str]
    window_days: int
    budget: float
    amount: float
    segment: str
    channel: str
    status: MaskingRuleTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleTemplateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleTemplateStatus) -> bool:
        match self.status:
            case MaskingRuleTemplateStatus.OPEN:
                return next_ == MaskingRuleTemplateStatus.REOPENED or next_ == MaskingRuleTemplateStatus.ARCHIVED
            case MaskingRuleTemplateStatus.IN_REVIEW:
                match next_:
                    case MaskingRuleTemplateStatus.REOPENED:
                        return True
                return False
            case MaskingRuleTemplateStatus.RESOLVED:
                match next_:
                    case MaskingRuleTemplateStatus.REOPENED:
                        return True
                return False
            case MaskingRuleTemplateStatus.REOPENED:
                match next_:
                    case MaskingRuleTemplateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: MaskingRuleTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'masking rule template'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(float(self.window_days) + self.budget, 2)

    def copy(self) -> MaskingRuleTemplate:
        return MaskingRuleTemplate(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            tags=self.tags,
            window_days=self.window_days,
            budget=self.budget,
            amount=self.amount,
            segment=self.segment,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_masking_rule_template(code: str, label: str) -> MaskingRuleTemplate:
    """Starts a masking rule template in status open."""
    return MaskingRuleTemplate(
        code=code,
        label=label,
        job_id="",
        tags=[],
        window_days=0,
        budget=0.0,
        amount=0.0,
        segment="",
        channel="",
        status=MaskingRuleTemplateStatus.OPEN,
    )


class MaskingRuleTemplateRule(Protocol):
    """A rule a masking rule template must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleTemplate) -> list[str]: ...


@dataclass
class MaskingRuleTemplateAmountRangeRule:
    min: float
    max: float

    def check(self, item: MaskingRuleTemplate) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRuleTemplateRequiredLabelRule:
    message: str

    def check(self, item: MaskingRuleTemplate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleTemplateSegmentLengthRule:
    max_length: int

    def check(self, item: MaskingRuleTemplate) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleTemplateRequiredSegmentRule:
    message: str

    def check(self, item: MaskingRuleTemplate) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleTemplateLabelLengthRule:
    max_length: int

    def check(self, item: MaskingRuleTemplate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleTemplateValidator:
    """Runs every rule of a masking rule template."""

    rules: list[MaskingRuleTemplateRule]

    def validate(self, item: MaskingRuleTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MaskingRuleTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_template_validator() -> MaskingRuleTemplateValidator:
    return MaskingRuleTemplateValidator(
        rules=[MaskingRuleTemplateAmountRangeRule(min=4.7, max=1354.0), MaskingRuleTemplateRequiredLabelRule(message="masking rule template needs an entry"), MaskingRuleTemplateSegmentLengthRule(max_length=64), MaskingRuleTemplateRequiredSegmentRule(message="masking rule template needs a value"), MaskingRuleTemplateLabelLengthRule(max_length=86400)],
    )


class MaskingRuleTemplateStore(Protocol):
    """Keeps masking rule templates by code."""

    def find(self, code: str) -> MaskingRuleTemplate | None: ...

    def save(self, item: MaskingRuleTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleTemplate]: ...


@dataclass
class MemoryMaskingRuleTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleTemplate]
    order: list[str]

    def find(self, code: str) -> MaskingRuleTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleTemplate) -> None:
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

    def list(self) -> list[MaskingRuleTemplate]:
        out: list[MaskingRuleTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_template_store() -> MaskingRuleTemplateStore:
    return MemoryMaskingRuleTemplateStore(items={}, order=[])


@dataclass
class CachedMaskingRuleTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleTemplateStore
    entries: dict[str, MaskingRuleTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleTemplate]:
        return self.inner.list()


def new_cached_masking_rule_template_store(
    inner: MemoryMaskingRuleTemplateStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleTemplateStore:
    return CachedMaskingRuleTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class MaskingRuleTemplateQuery:
    """Selects masking rule templates. Empty fields match all."""

    segment: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleTemplate) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleTemplate]) -> list[MaskingRuleTemplate]:
        matched: list[MaskingRuleTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_templates(
    store: MaskingRuleTemplateStore,
    query: MaskingRuleTemplateQuery,
) -> list[MaskingRuleTemplate]:
    return query.apply(store.list())


@dataclass
class MaskingRuleTemplateView:
    """How screens and exports show a masking rule template."""

    code: str
    label: str
    job_id: str
    window_days: str
    budget_text: str
    amount: str
    segment: str
    channel_text: str
    status_label: str


def to_masking_rule_template_view(item: MaskingRuleTemplate) -> MaskingRuleTemplateView:
    return MaskingRuleTemplateView(
        code=item.code,
        label=item.label,
        job_id=item.job_id,
        window_days=str(item.window_days),
        budget_text=format(item.budget, ".2f"),
        amount=format(item.amount, ".2f"),
        segment=truncate(item.segment, 40),
        channel_text=truncate(item.channel, 40),
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_template_views(items: list[MaskingRuleTemplate]) -> list[MaskingRuleTemplateView]:
    views: list[MaskingRuleTemplateView] = []
    for item in items:
        views.append(to_masking_rule_template_view(item))
    return views


def sum_masking_rule_template_view(view: MaskingRuleTemplateView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_budget = float(view.budget_text)
    parsed_amount = float(view.amount)
    return float(parsed_window_days) + parsed_budget + parsed_amount


@dataclass
class MaskingRuleTemplateDesk:
    """Moves masking rule templates through their life cycle and keeps a journal of what it did."""

    store: MaskingRuleTemplateStore
    validator: MaskingRuleTemplateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule template {code} not found")
        self.validator.require_valid(item)
        item.move_to(MaskingRuleTemplateStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MaskingRuleTemplateStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_masking_rule_template_desk(store: MaskingRuleTemplateStore, clock: Clock) -> MaskingRuleTemplateDesk:
    return MaskingRuleTemplateDesk(
        store=store,
        validator=default_masking_rule_template_validator(),
        clock=clock,
        journal=[],
    )


def probe_masking_rule_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("masking-rule-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_masking_rule_template(score: float) -> str:
    """Names the band a masking rule template score falls in."""
    if score < 12.6:
        return "medium"
    if score < 41.5:
        return "watch"
    if score < 93.4:
        return "low"
    return "high"
