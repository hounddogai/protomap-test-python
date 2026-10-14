"""Adaptive backfill templates: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveBackfillTemplateStatus(StrEnum):
    """Where a adaptive backfill template is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveBackfillTemplate:
    """One adaptive backfill template, with what the planners need to act on it."""

    code: str
    label: str
    timezone: str
    updated_at: int
    reviewer: str
    version: int
    revision: int
    status: AdaptiveBackfillTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveBackfillTemplateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveBackfillTemplateStatus) -> bool:
        match self.status:
            case AdaptiveBackfillTemplateStatus.NEW:
                return next_ == AdaptiveBackfillTemplateStatus.DONE
            case AdaptiveBackfillTemplateStatus.QUEUED:
                return next_ == AdaptiveBackfillTemplateStatus.RUNNING
            case AdaptiveBackfillTemplateStatus.RUNNING:
                match next_:
                    case AdaptiveBackfillTemplateStatus.DONE | AdaptiveBackfillTemplateStatus.FAILED:
                        return True
                return False
            case AdaptiveBackfillTemplateStatus.DONE:
                match next_:
                    case AdaptiveBackfillTemplateStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveBackfillTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive backfill template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{'adaptive backfill template'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.revision) - float(self.updated_at), 2)

    def copy(self) -> AdaptiveBackfillTemplate:
        return AdaptiveBackfillTemplate(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            updated_at=self.updated_at,
            reviewer=self.reviewer,
            version=self.version,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_backfill_template(code: str, label: str) -> AdaptiveBackfillTemplate:
    """Starts a adaptive backfill template in status new."""
    return AdaptiveBackfillTemplate(
        code=code,
        label=label,
        timezone="",
        updated_at=0,
        reviewer="",
        version=0,
        revision=0,
        status=AdaptiveBackfillTemplateStatus.NEW,
    )


class AdaptiveBackfillTemplateRule(Protocol):
    """A rule a adaptive backfill template must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveBackfillTemplate) -> list[str]: ...


@dataclass
class AdaptiveBackfillTemplateRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveBackfillTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveBackfillTemplateVersionRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveBackfillTemplate) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveBackfillTemplateCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveBackfillTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveBackfillTemplateLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveBackfillTemplate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveBackfillTemplateValidator:
    """Runs every rule of a adaptive backfill template."""

    rules: list[AdaptiveBackfillTemplateRule]

    def validate(self, item: AdaptiveBackfillTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveBackfillTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveBackfillTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_backfill_template_validator() -> AdaptiveBackfillTemplateValidator:
    return AdaptiveBackfillTemplateValidator(
        rules=[AdaptiveBackfillTemplateRequiredCodeRule(message="adaptive backfill template needs this field"), AdaptiveBackfillTemplateVersionRangeRule(min=32, max=1000), AdaptiveBackfillTemplateCodeLengthRule(max_length=64), AdaptiveBackfillTemplateLabelLengthRule(max_length=1000)],
    )


class AdaptiveBackfillTemplateStore(Protocol):
    """Keeps adaptive backfill templates by code."""

    def find(self, code: str) -> AdaptiveBackfillTemplate | None: ...

    def save(self, item: AdaptiveBackfillTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveBackfillTemplate]: ...


@dataclass
class MemoryAdaptiveBackfillTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveBackfillTemplate]
    order: list[str]

    def find(self, code: str) -> AdaptiveBackfillTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveBackfillTemplate) -> None:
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

    def list(self) -> list[AdaptiveBackfillTemplate]:
        out: list[AdaptiveBackfillTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_backfill_template_store() -> AdaptiveBackfillTemplateStore:
    return MemoryAdaptiveBackfillTemplateStore(items={}, order=[])


@dataclass
class CachedAdaptiveBackfillTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveBackfillTemplateStore
    entries: dict[str, AdaptiveBackfillTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveBackfillTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveBackfillTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveBackfillTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveBackfillTemplate]:
        return self.inner.list()


def new_cached_adaptive_backfill_template_store(
    inner: MemoryAdaptiveBackfillTemplateStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveBackfillTemplateStore:
    return CachedAdaptiveBackfillTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveBackfillTemplateQuery:
    """Selects adaptive backfill templates. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveBackfillTemplate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveBackfillTemplate]) -> list[AdaptiveBackfillTemplate]:
        matched: list[AdaptiveBackfillTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_backfill_templates(
    store: AdaptiveBackfillTemplateStore,
    query: AdaptiveBackfillTemplateQuery,
) -> list[AdaptiveBackfillTemplate]:
    return query.apply(store.list())


@dataclass
class AdaptiveBackfillTemplateView:
    """How screens and exports show a adaptive backfill template."""

    code_text: str
    label_text: str
    timezone_text: str
    updated_at_text: str
    reviewer: str
    version: str
    revision_text: str
    status_label: str


def to_adaptive_backfill_template_view(item: AdaptiveBackfillTemplate) -> AdaptiveBackfillTemplateView:
    return AdaptiveBackfillTemplateView(
        code_text=item.code,
        label_text=item.label,
        timezone_text=item.timezone,
        updated_at_text=str(item.updated_at),
        reviewer=truncate(item.reviewer, 64),
        version=str(item.version),
        revision_text=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_backfill_template_views(
    items: list[AdaptiveBackfillTemplate],
) -> list[AdaptiveBackfillTemplateView]:
    views: list[AdaptiveBackfillTemplateView] = []
    for item in items:
        views.append(to_adaptive_backfill_template_view(item))
    return views


def sum_adaptive_backfill_template_view(view: AdaptiveBackfillTemplateView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_version = int(view.version)
    parsed_revision = int(view.revision_text)
    return float(parsed_updated_at) + float(parsed_version) + float(parsed_revision)


@dataclass
class AdaptiveBackfillTemplateReport:
    """Totals of adaptive backfill templates by label."""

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


def build_adaptive_backfill_template_report(
    title: str,
    items: list[AdaptiveBackfillTemplate],
    clock: Clock,
) -> AdaptiveBackfillTemplateReport:
    groups: dict[str, list[AdaptiveBackfillTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveBackfillTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return AdaptiveBackfillTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveBackfillTemplateWorkflow:
    """Moves adaptive backfill templates through their life cycle and keeps a journal of what it did."""

    store: AdaptiveBackfillTemplateStore
    validator: AdaptiveBackfillTemplateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive backfill template {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveBackfillTemplateStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive backfill template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveBackfillTemplateStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_backfill_template_workflow(
    store: AdaptiveBackfillTemplateStore,
    clock: Clock,
) -> AdaptiveBackfillTemplateWorkflow:
    return AdaptiveBackfillTemplateWorkflow(
        store=store,
        validator=default_adaptive_backfill_template_validator(),
        clock=clock,
        journal=[],
    )


def adaptive_backfill_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93772.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93772.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_adaptive_backfill_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-backfill-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_backfill_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
