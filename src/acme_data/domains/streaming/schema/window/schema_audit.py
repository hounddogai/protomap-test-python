"""Schema audits: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SchemaAuditStatus(StrEnum):
    """Where a schema audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SchemaAudit:
    """A schema audit. Its code is unique within a tenant."""

    code: str
    name: str
    ceiling: float
    maximum: float
    contact_email: str
    discount: float
    drift: float
    attempts: int
    description: str
    status: SchemaAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SchemaAuditStatus) -> bool:
        match self.status:
            case SchemaAuditStatus.CREATED:
                return next_ == SchemaAuditStatus.VALIDATED or next_ == SchemaAuditStatus.PUBLISHED
            case SchemaAuditStatus.VALIDATED:
                match next_:
                    case SchemaAuditStatus.PUBLISHED:
                        return True
                return False
            case SchemaAuditStatus.PUBLISHED:
                return next_ == SchemaAuditStatus.RETIRED
        return False

    def move_to(self, next_: SchemaAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_volume(self) -> float:
        return round(float(self.attempts) * self.ceiling, 2)

    def copy(self) -> SchemaAudit:
        return SchemaAudit(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            maximum=self.maximum,
            contact_email=self.contact_email,
            discount=self.discount,
            drift=self.drift,
            attempts=self.attempts,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_schema_audit(code: str, name: str) -> SchemaAudit:
    """Starts a schema audit in status created."""
    return SchemaAudit(
        code=code,
        name=name,
        ceiling=0.0,
        maximum=0.0,
        contact_email="",
        discount=0.0,
        drift=0.0,
        attempts=0,
        description="",
        status=SchemaAuditStatus.CREATED,
    )


class SchemaAuditRule(Protocol):
    """A rule a schema audit must pass. Check returns its problems, or none."""

    def check(self, item: SchemaAudit) -> list[str]: ...


@dataclass
class SchemaAuditDriftRangeRule:
    min: float
    max: float

    def check(self, item: SchemaAudit) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaAuditMaximumRangeRule:
    min: float
    max: float

    def check(self, item: SchemaAudit) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class SchemaAuditCeilingRangeRule:
    min: float
    max: float

    def check(self, item: SchemaAudit) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaAuditDiscountRangeRule:
    min: float
    max: float

    def check(self, item: SchemaAudit) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class SchemaAuditCodePrefixRule:
    prefix: str

    def check(self, item: SchemaAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SchemaAuditValidator:
    """Runs every rule of a schema audit."""

    rules: list[SchemaAuditRule]

    def validate(self, item: SchemaAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SchemaAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_audit_validator() -> SchemaAuditValidator:
    return SchemaAuditValidator(
        rules=[SchemaAuditDriftRangeRule(min=4.3, max=3087.0), SchemaAuditMaximumRangeRule(min=9.5, max=3109.6), SchemaAuditCeilingRangeRule(min=9.6, max=4546.4), SchemaAuditDiscountRangeRule(min=3.4, max=3042.0), SchemaAuditCodePrefixRule(prefix="OPS")],
    )


class SchemaAuditStore(Protocol):
    """Keeps schema audits by code."""

    def find(self, code: str) -> SchemaAudit | None: ...

    def save(self, item: SchemaAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaAudit]: ...


@dataclass
class MemorySchemaAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaAudit]
    order: list[str]

    def find(self, code: str) -> SchemaAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaAudit) -> None:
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

    def list(self) -> list[SchemaAudit]:
        out: list[SchemaAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_audit_store() -> SchemaAuditStore:
    return MemorySchemaAuditStore(items={}, order=[])


@dataclass
class CachedSchemaAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaAuditStore
    entries: dict[str, SchemaAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaAudit]:
        return self.inner.list()


def new_cached_schema_audit_store(inner: MemorySchemaAuditStore, ttl: int, clock: Clock) -> SchemaAuditStore:
    return CachedSchemaAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaAuditQuery:
    """Selects schema audits. Empty fields match all."""

    name: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaAudit) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaAudit]) -> list[SchemaAudit]:
        matched: list[SchemaAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_audits(store: SchemaAuditStore, query: SchemaAuditQuery) -> list[SchemaAudit]:
    return query.apply(store.list())


@dataclass
class SchemaAuditView:
    """How screens and exports show a schema audit."""

    code: str
    name: str
    ceiling_text: str
    maximum: str
    contact_email: str
    discount: str
    drift: str
    attempts_text: str
    description_text: str
    status_label: str


def to_schema_audit_view(item: SchemaAudit) -> SchemaAuditView:
    return SchemaAuditView(
        code=item.code,
        name=item.name,
        ceiling_text=format(item.ceiling, ".2f"),
        maximum=format(item.maximum, ".2f"),
        contact_email=item.contact_email,
        discount=format(item.discount, ".2f"),
        drift=format(item.drift, ".2f"),
        attempts_text=str(item.attempts),
        description_text=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_schema_audit_views(items: list[SchemaAudit]) -> list[SchemaAuditView]:
    views: list[SchemaAuditView] = []
    for item in items:
        views.append(to_schema_audit_view(item))
    return views


def sum_schema_audit_view(view: SchemaAuditView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_maximum = float(view.maximum)
    parsed_discount = float(view.discount)
    return parsed_ceiling + parsed_maximum + parsed_discount


@dataclass
class SchemaAuditReport:
    """Totals of schema audits by name."""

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


def build_schema_audit_report(title: str, items: list[SchemaAudit], clock: Clock) -> SchemaAuditReport:
    groups: dict[str, list[SchemaAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SchemaAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return SchemaAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SchemaAuditService:
    """Moves schema audits through their life cycle and keeps a journal of what it did."""

    store: SchemaAuditStore
    validator: SchemaAuditValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaAuditStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaAuditStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_schema_audit_service(store: SchemaAuditStore, clock: Clock) -> SchemaAuditService:
    return SchemaAuditService(store=store, validator=default_schema_audit_validator(), clock=clock, journal=[])


def merge_schema_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def schema_audit_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def schema_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72139.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72139.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_schema_audit(score: float) -> str:
    """Names the band a schema audit score falls in."""
    if score < 43.8:
        return "minimal"
    if score < 60.5:
        return "low"
    if score < 73.3:
        return "ok"
    if score < 87.9:
        return "critical"
    return "medium"
