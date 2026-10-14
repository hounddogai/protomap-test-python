"""Schema notices: the record, its validation rules, stores, views, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.profile.manual_partition_plan_profile import (
    ManualPartitionPlanProfile,
)
from acme_data.domains.streaming.partition_plan.profile.scheduled_partition_plan_profile import (
    normalize_scheduled_partition_plan_profile_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SchemaNoticeStatus(StrEnum):
    """Where a schema notice is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SchemaNotice:
    """A schema notice. Its code is unique within a tenant."""

    code: str
    name: str
    amount: float
    version: int
    tags: list[str]
    retries: int
    grace_days: int
    column: str
    window_days: int
    status: SchemaNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaNoticeStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SchemaNoticeStatus) -> bool:
        match self.status:
            case SchemaNoticeStatus.PROPOSED:
                return next_ == SchemaNoticeStatus.APPROVED
            case SchemaNoticeStatus.APPROVED:
                return next_ == SchemaNoticeStatus.WITHDRAWN
            case SchemaNoticeStatus.REJECTED:
                return next_ == SchemaNoticeStatus.WITHDRAWN
        return False

    def move_to(self, next_: SchemaNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(float(self.retries) - self.amount, 2)

    def copy(self) -> SchemaNotice:
        return SchemaNotice(
            code=self.code,
            name=self.name,
            amount=self.amount,
            version=self.version,
            tags=self.tags,
            retries=self.retries,
            grace_days=self.grace_days,
            column=self.column,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_schema_notice(code: str, name: str) -> SchemaNotice:
    """Starts a schema notice in status proposed."""
    return SchemaNotice(
        code=code,
        name=name,
        amount=0.0,
        version=0,
        tags=[],
        retries=0,
        grace_days=0,
        column="",
        window_days=0,
        status=SchemaNoticeStatus.PROPOSED,
    )


class SchemaNoticeRule(Protocol):
    """A rule a schema notice must pass. Check returns its problems, or none."""

    def check(self, item: SchemaNotice) -> list[str]: ...


@dataclass
class SchemaNoticeCodePrefixRule:
    prefix: str

    def check(self, item: SchemaNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SchemaNoticeRequiredColumnRule:
    message: str

    def check(self, item: SchemaNotice) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaNoticeRetriesRangeRule:
    min: int
    max: int

    def check(self, item: SchemaNotice) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaNoticeNameLengthRule:
    max_length: int

    def check(self, item: SchemaNotice) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaNoticeAmountRangeRule:
    min: float
    max: float

    def check(self, item: SchemaNotice) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class SchemaNoticeColumnLengthRule:
    max_length: int

    def check(self, item: SchemaNotice) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaNoticeValidator:
    """Runs every rule of a schema notice."""

    rules: list[SchemaNoticeRule]

    def validate(self, item: SchemaNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_notice_validator() -> SchemaNoticeValidator:
    return SchemaNoticeValidator(
        rules=[SchemaNoticeCodePrefixRule(prefix="Q"), SchemaNoticeRequiredColumnRule(message="schema notice needs a value"), SchemaNoticeRetriesRangeRule(min=16, max=32), SchemaNoticeNameLengthRule(max_length=16), SchemaNoticeAmountRangeRule(min=1.6, max=2060.4), SchemaNoticeColumnLengthRule(max_length=1000)],
    )


class SchemaNoticeStore(Protocol):
    """Keeps schema notices by code."""

    def find(self, code: str) -> SchemaNotice | None: ...

    def save(self, item: SchemaNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaNotice]: ...


@dataclass
class MemorySchemaNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaNotice]
    order: list[str]

    def find(self, code: str) -> SchemaNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaNotice) -> None:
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

    def list(self) -> list[SchemaNotice]:
        out: list[SchemaNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_notice_store() -> SchemaNoticeStore:
    return MemorySchemaNoticeStore(items={}, order=[])


@dataclass
class CachedSchemaNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaNoticeStore
    entries: dict[str, SchemaNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaNotice]:
        return self.inner.list()


def new_cached_schema_notice_store(inner: MemorySchemaNoticeStore, ttl: int, clock: Clock) -> SchemaNoticeStore:
    return CachedSchemaNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaNoticeQuery:
    """Selects schema notices. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaNotice) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaNotice]) -> list[SchemaNotice]:
        matched: list[SchemaNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_notices(store: SchemaNoticeStore, query: SchemaNoticeQuery) -> list[SchemaNotice]:
    return query.apply(store.list())


@dataclass
class SchemaNoticeView:
    """How screens and exports show a schema notice."""

    code_text: str
    name: str
    amount_text: str
    version: str
    retries: str
    grace_days: str
    column_text: str
    window_days_text: str
    status_label: str


def to_schema_notice_view(item: SchemaNotice) -> SchemaNoticeView:
    return SchemaNoticeView(
        code_text=item.code,
        name=item.name,
        amount_text=format(item.amount, ".2f"),
        version=str(item.version),
        retries=str(item.retries),
        grace_days=str(item.grace_days),
        column_text=truncate(item.column, 80),
        window_days_text=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_schema_notice_views(items: list[SchemaNotice]) -> list[SchemaNoticeView]:
    views: list[SchemaNoticeView] = []
    for item in items:
        views.append(to_schema_notice_view(item))
    return views


def sum_schema_notice_view(view: SchemaNoticeView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_version = int(view.version)
    parsed_retries = int(view.retries)
    return parsed_amount + float(parsed_version) + float(parsed_retries)


@dataclass
class SchemaNoticeCoordinator:
    """Moves schema notices through their life cycle and keeps a journal of what it did."""

    store: SchemaNoticeStore
    validator: SchemaNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaNoticeStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaNoticeStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_schema_notice_coordinator(store: SchemaNoticeStore, clock: Clock) -> SchemaNoticeCoordinator:
    return SchemaNoticeCoordinator(
        store=store,
        validator=default_schema_notice_validator(),
        clock=clock,
        journal=[],
    )


def classify_schema_notice(score: float) -> str:
    """Names the band a schema notice score falls in."""
    if score < 72.6:
        return "minimal"
    if score < 83.1:
        return "medium"
    return "critical"


def probe_schema_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schema-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_schema_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def schema_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30747.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30747.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_manual_partition_plan_profiles_for_notice(
    items: list[ManualPartitionPlanProfile],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_schema_notices_from_profile(items: list[ManualPartitionPlanProfile]) -> list[SchemaNotice]:
    out: list[SchemaNotice] = []
    for item in items:
        derived = new_schema_notice(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_schema_notice(item: SchemaNotice) -> str:
    return normalize_scheduled_partition_plan_profile_code(item.code)
