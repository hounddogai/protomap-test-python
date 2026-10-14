"""Mapping budgets: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MappingBudgetStatus(StrEnum):
    """Where a mapping budget is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class MappingBudget:
    """A mapping budget. Its code is unique within a tenant."""

    code: str
    name: str
    external_ref: str
    bytes_scanned: int
    archived: bool
    version: int
    category: str
    region: str
    feature_name: str
    owner_id: str
    status: MappingBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingBudgetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: MappingBudgetStatus) -> bool:
        match self.status:
            case MappingBudgetStatus.OPEN:
                return next_ == MappingBudgetStatus.IN_REVIEW or next_ == MappingBudgetStatus.ARCHIVED
            case MappingBudgetStatus.IN_REVIEW:
                match next_:
                    case MappingBudgetStatus.REOPENED:
                        return True
                return False
            case MappingBudgetStatus.RESOLVED:
                return next_ == MappingBudgetStatus.REOPENED or next_ == MappingBudgetStatus.ARCHIVED
            case MappingBudgetStatus.REOPENED:
                return next_ == MappingBudgetStatus.ARCHIVED
        return False

    def move_to(self, next_: MappingBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'mapping budget'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.version) - float(self.bytes_scanned), 2)

    def copy(self) -> MappingBudget:
        return MappingBudget(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            bytes_scanned=self.bytes_scanned,
            archived=self.archived,
            version=self.version,
            category=self.category,
            region=self.region,
            feature_name=self.feature_name,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_mapping_budget(code: str, name: str) -> MappingBudget:
    """Starts a mapping budget in status open."""
    return MappingBudget(
        code=code,
        name=name,
        external_ref="",
        bytes_scanned=0,
        archived=False,
        version=0,
        category="",
        region="",
        feature_name="",
        owner_id="",
        status=MappingBudgetStatus.OPEN,
    )


class MappingBudgetRule(Protocol):
    """A rule a mapping budget must pass. Check returns its problems, or none."""

    def check(self, item: MappingBudget) -> list[str]: ...


@dataclass
class MappingBudgetArchivedGuardRule:
    limit: int

    def check(self, item: MappingBudget) -> list[str]:
        if item.archived and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while archived"]
        return []


@dataclass
class MappingBudgetCategoryLengthRule:
    max_length: int

    def check(self, item: MappingBudget) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingBudgetNameLengthRule:
    max_length: int

    def check(self, item: MappingBudget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingBudgetRequiredCodeRule:
    message: str

    def check(self, item: MappingBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingBudgetVersionRangeRule:
    min: int
    max: int

    def check(self, item: MappingBudget) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class MappingBudgetCodePrefixRule:
    prefix: str

    def check(self, item: MappingBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MappingBudgetValidator:
    """Runs every rule of a mapping budget."""

    rules: list[MappingBudgetRule]

    def validate(self, item: MappingBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MappingBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_budget_validator() -> MappingBudgetValidator:
    return MappingBudgetValidator(
        rules=[MappingBudgetArchivedGuardRule(limit=255), MappingBudgetCategoryLengthRule(max_length=255), MappingBudgetNameLengthRule(max_length=255), MappingBudgetRequiredCodeRule(message="mapping budget needs a value"), MappingBudgetVersionRangeRule(min=64, max=120), MappingBudgetCodePrefixRule(prefix="OPS")],
    )


class MappingBudgetStore(Protocol):
    """Keeps mapping budgets by code."""

    def find(self, code: str) -> MappingBudget | None: ...

    def save(self, item: MappingBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingBudget]: ...


@dataclass
class MemoryMappingBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingBudget]
    order: list[str]

    def find(self, code: str) -> MappingBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingBudget) -> None:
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

    def list(self) -> list[MappingBudget]:
        out: list[MappingBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_budget_store() -> MappingBudgetStore:
    return MemoryMappingBudgetStore(items={}, order=[])


@dataclass
class CachedMappingBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingBudgetStore
    entries: dict[str, MappingBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingBudget]:
        return self.inner.list()


def new_cached_mapping_budget_store(inner: MemoryMappingBudgetStore, ttl: int, clock: Clock) -> MappingBudgetStore:
    return CachedMappingBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingBudgetQuery:
    """Selects mapping budgets. Empty fields match all."""

    category: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: MappingBudget) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingBudget]) -> list[MappingBudget]:
        matched: list[MappingBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_budgets(store: MappingBudgetStore, query: MappingBudgetQuery) -> list[MappingBudget]:
    return query.apply(store.list())


@dataclass
class MappingBudgetView:
    """How screens and exports show a mapping budget."""

    code: str
    name: str
    external_ref: str
    bytes_scanned: str
    archived_text: str
    version: str
    category_text: str
    region: str
    feature_name: str
    owner_id: str
    status_label: str


def to_mapping_budget_view(item: MappingBudget) -> MappingBudgetView:
    return MappingBudgetView(
        code=item.code,
        name=item.name,
        external_ref=truncate(item.external_ref, 80),
        bytes_scanned=str(item.bytes_scanned),
        archived_text=f"{item.archived}",
        version=str(item.version),
        category_text=item.category,
        region=truncate(item.region, 40),
        feature_name=item.feature_name,
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_mapping_budget_views(items: list[MappingBudget]) -> list[MappingBudgetView]:
    views: list[MappingBudgetView] = []
    for item in items:
        views.append(to_mapping_budget_view(item))
    return views


def sum_mapping_budget_view(view: MappingBudgetView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_version = int(view.version)
    return float(parsed_bytes_scanned) + float(parsed_version)


@dataclass
class MappingBudgetReport:
    """Totals of mapping budgets by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_mapping_budget_report(title: str, items: list[MappingBudget], clock: Clock) -> MappingBudgetReport:
    groups: dict[str, list[MappingBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MappingBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return MappingBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MappingBudgetDesk:
    """Moves mapping budgets through their life cycle and keeps a journal of what it did."""

    store: MappingBudgetStore
    validator: MappingBudgetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(MappingBudgetStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MappingBudgetStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_mapping_budget_desk(store: MappingBudgetStore, clock: Clock) -> MappingBudgetDesk:
    return MappingBudgetDesk(store=store, validator=default_mapping_budget_validator(), clock=clock, journal=[])


def probe_mapping_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("mapping-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_mapping_budget(score: float) -> str:
    """Names the band a mapping budget score falls in."""
    if score < 11.8:
        return "medium"
    if score < 40.0:
        return "high"
    if score < 50.0:
        return "low"
    if score < 89.8:
        return "minimal"
    return "elevated"
