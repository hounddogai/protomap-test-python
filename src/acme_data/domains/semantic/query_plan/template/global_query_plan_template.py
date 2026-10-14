"""Global query plan templates: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class GlobalQueryPlanTemplateStatus(StrEnum):
    """Where a global query plan template is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalQueryPlanTemplate:
    """A global query plan template as the query plan team keeps it."""

    code: str
    title: str
    margin: float
    pinned: bool
    archived: bool
    retries: int
    created_at: int
    column: str
    reviewer: str
    external_ref: str
    region: str
    status: GlobalQueryPlanTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalQueryPlanTemplateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalQueryPlanTemplateStatus) -> bool:
        match self.status:
            case GlobalQueryPlanTemplateStatus.PLANNED:
                match next_:
                    case GlobalQueryPlanTemplateStatus.COMPLETED:
                        return True
                return False
            case GlobalQueryPlanTemplateStatus.SCHEDULED:
                match next_:
                    case GlobalQueryPlanTemplateStatus.CANCELLED:
                        return True
                return False
            case GlobalQueryPlanTemplateStatus.IN_PROGRESS:
                match next_:
                    case GlobalQueryPlanTemplateStatus.CANCELLED:
                        return True
                return False
            case GlobalQueryPlanTemplateStatus.COMPLETED:
                match next_:
                    case GlobalQueryPlanTemplateStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalQueryPlanTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global query plan template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_value(self) -> float:
        return round(float(self.created_at) + self.margin, 2)

    def copy(self) -> GlobalQueryPlanTemplate:
        return GlobalQueryPlanTemplate(
            code=self.code,
            title=self.title,
            margin=self.margin,
            pinned=self.pinned,
            archived=self.archived,
            retries=self.retries,
            created_at=self.created_at,
            column=self.column,
            reviewer=self.reviewer,
            external_ref=self.external_ref,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_global_query_plan_template(code: str, title: str) -> GlobalQueryPlanTemplate:
    """Starts a global query plan template in status planned."""
    return GlobalQueryPlanTemplate(
        code=code,
        title=title,
        margin=0.0,
        pinned=False,
        archived=False,
        retries=0,
        created_at=0,
        column="",
        reviewer="",
        external_ref="",
        region="",
        status=GlobalQueryPlanTemplateStatus.PLANNED,
    )


class GlobalQueryPlanTemplateRule(Protocol):
    """A rule a global query plan template must pass. Check returns its problems, or none."""

    def check(self, item: GlobalQueryPlanTemplate) -> list[str]: ...


@dataclass
class GlobalQueryPlanTemplateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: GlobalQueryPlanTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class GlobalQueryPlanTemplateCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalQueryPlanTemplate) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class GlobalQueryPlanTemplateRequiredCodeRule:
    message: str

    def check(self, item: GlobalQueryPlanTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalQueryPlanTemplateRequiredReviewerRule:
    message: str

    def check(self, item: GlobalQueryPlanTemplate) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalQueryPlanTemplateTitleLengthRule:
    max_length: int

    def check(self, item: GlobalQueryPlanTemplate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalQueryPlanTemplateValidator:
    """Runs every rule of a global query plan template."""

    rules: list[GlobalQueryPlanTemplateRule]

    def validate(self, item: GlobalQueryPlanTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalQueryPlanTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalQueryPlanTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_query_plan_template_validator() -> GlobalQueryPlanTemplateValidator:
    return GlobalQueryPlanTemplateValidator(
        rules=[GlobalQueryPlanTemplateAllowedCodeRule(allowed=[]), GlobalQueryPlanTemplateCreatedAtRangeRule(min=120, max=3600), GlobalQueryPlanTemplateRequiredCodeRule(message="global query plan template needs an entry"), GlobalQueryPlanTemplateRequiredReviewerRule(message="global query plan template needs a value"), GlobalQueryPlanTemplateTitleLengthRule(max_length=32)],
    )


class GlobalQueryPlanTemplateStore(Protocol):
    """Keeps global query plan templates by code."""

    def find(self, code: str) -> GlobalQueryPlanTemplate | None: ...

    def save(self, item: GlobalQueryPlanTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalQueryPlanTemplate]: ...


@dataclass
class MemoryGlobalQueryPlanTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalQueryPlanTemplate]
    order: list[str]

    def find(self, code: str) -> GlobalQueryPlanTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalQueryPlanTemplate) -> None:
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

    def list(self) -> list[GlobalQueryPlanTemplate]:
        out: list[GlobalQueryPlanTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_query_plan_template_store() -> GlobalQueryPlanTemplateStore:
    return MemoryGlobalQueryPlanTemplateStore(items={}, order=[])


@dataclass
class CachedGlobalQueryPlanTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalQueryPlanTemplateStore
    entries: dict[str, GlobalQueryPlanTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalQueryPlanTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalQueryPlanTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalQueryPlanTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalQueryPlanTemplate]:
        return self.inner.list()


def new_cached_global_query_plan_template_store(
    inner: MemoryGlobalQueryPlanTemplateStore,
    ttl: int,
    clock: Clock,
) -> GlobalQueryPlanTemplateStore:
    return CachedGlobalQueryPlanTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalQueryPlanTemplateQuery:
    """Selects global query plan templates. Empty fields match all."""

    region: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalQueryPlanTemplate) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalQueryPlanTemplate]) -> list[GlobalQueryPlanTemplate]:
        matched: list[GlobalQueryPlanTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_query_plan_templates(
    store: GlobalQueryPlanTemplateStore,
    query: GlobalQueryPlanTemplateQuery,
) -> list[GlobalQueryPlanTemplate]:
    return query.apply(store.list())


@dataclass
class GlobalQueryPlanTemplateView:
    """How screens and exports show a global query plan template."""

    code_text: str
    title: str
    margin: str
    pinned: str
    archived: str
    retries: str
    created_at_text: str
    column: str
    reviewer: str
    external_ref_text: str
    region: str
    status_label: str


def to_global_query_plan_template_view(item: GlobalQueryPlanTemplate) -> GlobalQueryPlanTemplateView:
    return GlobalQueryPlanTemplateView(
        code_text=item.code,
        title=truncate(item.title, 64),
        margin=format(item.margin, ".2f"),
        pinned=f"{item.pinned}",
        archived=f"{item.archived}",
        retries=str(item.retries),
        created_at_text=str(item.created_at),
        column=item.column,
        reviewer=truncate(item.reviewer, 80),
        external_ref_text=item.external_ref,
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_global_query_plan_template_views(items: list[GlobalQueryPlanTemplate]) -> list[GlobalQueryPlanTemplateView]:
    views: list[GlobalQueryPlanTemplateView] = []
    for item in items:
        views.append(to_global_query_plan_template_view(item))
    return views


def sum_global_query_plan_template_view(view: GlobalQueryPlanTemplateView) -> float:
    parsed_margin = float(view.margin)
    parsed_retries = int(view.retries)
    parsed_created_at = int(view.created_at_text)
    return parsed_margin + float(parsed_retries) + float(parsed_created_at)


@dataclass
class GlobalQueryPlanTemplateManager:
    """Moves global query plan templates through their life cycle and keeps a journal of what it did."""

    store: GlobalQueryPlanTemplateStore
    validator: GlobalQueryPlanTemplateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global query plan template {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalQueryPlanTemplateStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global query plan template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalQueryPlanTemplateStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_global_query_plan_template_manager(
    store: GlobalQueryPlanTemplateStore,
    clock: Clock,
) -> GlobalQueryPlanTemplateManager:
    return GlobalQueryPlanTemplateManager(
        store=store,
        validator=default_global_query_plan_template_validator(),
        clock=clock,
        journal=[],
    )


def normalize_global_query_plan_template_code(code: str) -> str:
    """Puts a global query plan template code in its canonical GQPT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GQPT-"):
        return clean
    return f"GQPT-{clean.replace(' ', '-')}"


def merge_global_query_plan_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
