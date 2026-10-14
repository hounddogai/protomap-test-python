"""Idle cluster templates: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IdleClusterTemplateStatus(StrEnum):
    """Where a idle cluster template is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class IdleClusterTemplate:
    """A idle cluster template as the idle cluster team keeps it."""

    code: str
    title: str
    weight: float
    cost: float
    quantity: int
    status: IdleClusterTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterTemplateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterTemplateStatus) -> bool:
        match self.status:
            case IdleClusterTemplateStatus.CREATED:
                return next_ == IdleClusterTemplateStatus.VALIDATED or next_ == IdleClusterTemplateStatus.RETIRED
            case IdleClusterTemplateStatus.VALIDATED:
                return next_ == IdleClusterTemplateStatus.RETIRED
            case IdleClusterTemplateStatus.PUBLISHED:
                match next_:
                    case IdleClusterTemplateStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_total(self) -> float:
        return round(self.cost + float(self.quantity), 2)

    def copy(self) -> IdleClusterTemplate:
        return IdleClusterTemplate(
            code=self.code,
            title=self.title,
            weight=self.weight,
            cost=self.cost,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_idle_cluster_template(code: str, title: str) -> IdleClusterTemplate:
    """Starts a idle cluster template in status created."""
    return IdleClusterTemplate(
        code=code,
        title=title,
        weight=0.0,
        cost=0.0,
        quantity=0,
        status=IdleClusterTemplateStatus.CREATED,
    )


class IdleClusterTemplateRule(Protocol):
    """A rule a idle cluster template must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterTemplate) -> list[str]: ...


@dataclass
class IdleClusterTemplateAllowedTitleRule:
    allowed: list[str]

    def check(self, item: IdleClusterTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class IdleClusterTemplateCodePrefixRule:
    prefix: str

    def check(self, item: IdleClusterTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IdleClusterTemplateWeightRangeRule:
    min: float
    max: float

    def check(self, item: IdleClusterTemplate) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterTemplateValidator:
    """Runs every rule of a idle cluster template."""

    rules: list[IdleClusterTemplateRule]

    def validate(self, item: IdleClusterTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_template_validator() -> IdleClusterTemplateValidator:
    return IdleClusterTemplateValidator(
        rules=[IdleClusterTemplateAllowedTitleRule(allowed=[]), IdleClusterTemplateCodePrefixRule(prefix="X"), IdleClusterTemplateWeightRangeRule(min=6.4, max=612.7)],
    )


class IdleClusterTemplateStore(Protocol):
    """Keeps idle cluster templates by code."""

    def find(self, code: str) -> IdleClusterTemplate | None: ...

    def save(self, item: IdleClusterTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterTemplate]: ...


@dataclass
class MemoryIdleClusterTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterTemplate]
    order: list[str]

    def find(self, code: str) -> IdleClusterTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterTemplate) -> None:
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

    def list(self) -> list[IdleClusterTemplate]:
        out: list[IdleClusterTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_template_store() -> IdleClusterTemplateStore:
    return MemoryIdleClusterTemplateStore(items={}, order=[])


@dataclass
class CachedIdleClusterTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterTemplateStore
    entries: dict[str, IdleClusterTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterTemplate]:
        return self.inner.list()


def new_cached_idle_cluster_template_store(
    inner: MemoryIdleClusterTemplateStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterTemplateStore:
    return CachedIdleClusterTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IdleClusterTemplateQuery:
    """Selects idle cluster templates. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterTemplate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterTemplate]) -> list[IdleClusterTemplate]:
        matched: list[IdleClusterTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_templates(
    store: IdleClusterTemplateStore,
    query: IdleClusterTemplateQuery,
) -> list[IdleClusterTemplate]:
    return query.apply(store.list())


@dataclass
class IdleClusterTemplateView:
    """How screens and exports show a idle cluster template."""

    code_text: str
    title: str
    weight: str
    cost: str
    quantity: str
    status_label: str


def to_idle_cluster_template_view(item: IdleClusterTemplate) -> IdleClusterTemplateView:
    return IdleClusterTemplateView(
        code_text=truncate(item.code, 80),
        title=item.title,
        weight=format(item.weight, ".2f"),
        cost=format(item.cost, ".2f"),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_template_views(items: list[IdleClusterTemplate]) -> list[IdleClusterTemplateView]:
    views: list[IdleClusterTemplateView] = []
    for item in items:
        views.append(to_idle_cluster_template_view(item))
    return views


def sum_idle_cluster_template_view(view: IdleClusterTemplateView) -> float:
    parsed_weight = float(view.weight)
    parsed_cost = float(view.cost)
    parsed_quantity = int(view.quantity)
    return parsed_weight + parsed_cost + float(parsed_quantity)


@dataclass
class IdleClusterTemplateReport:
    """Totals of idle cluster templates by title."""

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


def build_idle_cluster_template_report(
    title: str,
    items: list[IdleClusterTemplate],
    clock: Clock,
) -> IdleClusterTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return IdleClusterTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IdleClusterTemplateWorkflow:
    """Moves idle cluster templates through their life cycle and keeps a journal of what it did."""

    store: IdleClusterTemplateStore
    validator: IdleClusterTemplateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster template {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterTemplateStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterTemplateStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_idle_cluster_template_workflow(
    store: IdleClusterTemplateStore,
    clock: Clock,
) -> IdleClusterTemplateWorkflow:
    return IdleClusterTemplateWorkflow(
        store=store,
        validator=default_idle_cluster_template_validator(),
        clock=clock,
        journal=[],
    )


def merge_idle_cluster_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_idle_cluster_template(score: float) -> str:
    """Names the band a idle cluster template score falls in."""
    if score < 35.3:
        return "minimal"
    if score < 68.0:
        return "ok"
    return "elevated"
