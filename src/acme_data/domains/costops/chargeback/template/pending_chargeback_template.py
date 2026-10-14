"""Pending chargeback templates: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingChargebackTemplateStatus(StrEnum):
    """Where a pending chargeback template is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingChargebackTemplate:
    """A pending chargeback template. Its code is unique within a tenant."""

    code: str
    label: str
    schema_version: int
    watermark: int
    model_id: str
    country: str
    rate: float
    maximum: float
    category: str
    column: str
    priority: int
    status: PendingChargebackTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingChargebackTemplateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingChargebackTemplateStatus) -> bool:
        match self.status:
            case PendingChargebackTemplateStatus.PROPOSED:
                match next_:
                    case PendingChargebackTemplateStatus.REJECTED | PendingChargebackTemplateStatus.WITHDRAWN:
                        return True
                return False
            case PendingChargebackTemplateStatus.APPROVED:
                return next_ == PendingChargebackTemplateStatus.REJECTED or next_ == PendingChargebackTemplateStatus.WITHDRAWN
            case PendingChargebackTemplateStatus.REJECTED:
                match next_:
                    case PendingChargebackTemplateStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PendingChargebackTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending chargeback template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_value(self) -> float:
        return round(float(self.priority) + self.maximum, 2)

    def copy(self) -> PendingChargebackTemplate:
        return PendingChargebackTemplate(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            watermark=self.watermark,
            model_id=self.model_id,
            country=self.country,
            rate=self.rate,
            maximum=self.maximum,
            category=self.category,
            column=self.column,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_pending_chargeback_template(code: str, label: str) -> PendingChargebackTemplate:
    """Starts a pending chargeback template in status proposed."""
    return PendingChargebackTemplate(
        code=code,
        label=label,
        schema_version=0,
        watermark=0,
        model_id="",
        country="",
        rate=0.0,
        maximum=0.0,
        category="",
        column="",
        priority=0,
        status=PendingChargebackTemplateStatus.PROPOSED,
    )


class PendingChargebackTemplateRule(Protocol):
    """A rule a pending chargeback template must pass. Check returns its problems, or none."""

    def check(self, item: PendingChargebackTemplate) -> list[str]: ...


@dataclass
class PendingChargebackTemplateRateRangeRule:
    min: float
    max: float

    def check(self, item: PendingChargebackTemplate) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class PendingChargebackTemplateAllowedColumnRule:
    allowed: list[str]

    def check(self, item: PendingChargebackTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is expired"]
        return []


@dataclass
class PendingChargebackTemplateRequiredCountryRule:
    message: str

    def check(self, item: PendingChargebackTemplate) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingChargebackTemplateValidator:
    """Runs every rule of a pending chargeback template."""

    rules: list[PendingChargebackTemplateRule]

    def validate(self, item: PendingChargebackTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingChargebackTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingChargebackTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_chargeback_template_validator() -> PendingChargebackTemplateValidator:
    return PendingChargebackTemplateValidator(
        rules=[PendingChargebackTemplateRateRangeRule(min=6.8, max=2391.0), PendingChargebackTemplateAllowedColumnRule(allowed=["default", "rolling", "regional"]), PendingChargebackTemplateRequiredCountryRule(message="pending chargeback template needs this field")],
    )


class PendingChargebackTemplateStore(Protocol):
    """Keeps pending chargeback templates by code."""

    def find(self, code: str) -> PendingChargebackTemplate | None: ...

    def save(self, item: PendingChargebackTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingChargebackTemplate]: ...


@dataclass
class MemoryPendingChargebackTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingChargebackTemplate]
    order: list[str]

    def find(self, code: str) -> PendingChargebackTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingChargebackTemplate) -> None:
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

    def list(self) -> list[PendingChargebackTemplate]:
        out: list[PendingChargebackTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_chargeback_template_store() -> PendingChargebackTemplateStore:
    return MemoryPendingChargebackTemplateStore(items={}, order=[])


@dataclass
class CachedPendingChargebackTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingChargebackTemplateStore
    entries: dict[str, PendingChargebackTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingChargebackTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingChargebackTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingChargebackTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingChargebackTemplate]:
        return self.inner.list()


def new_cached_pending_chargeback_template_store(
    inner: MemoryPendingChargebackTemplateStore,
    ttl: int,
    clock: Clock,
) -> PendingChargebackTemplateStore:
    return CachedPendingChargebackTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingChargebackTemplateQuery:
    """Selects pending chargeback templates. Empty fields match all."""

    country: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingChargebackTemplate) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingChargebackTemplate]) -> list[PendingChargebackTemplate]:
        matched: list[PendingChargebackTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_chargeback_templates(
    store: PendingChargebackTemplateStore,
    query: PendingChargebackTemplateQuery,
) -> list[PendingChargebackTemplate]:
    return query.apply(store.list())


@dataclass
class PendingChargebackTemplateReport:
    """Totals of pending chargeback templates by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_pending_chargeback_template_report(
    title: str,
    items: list[PendingChargebackTemplate],
    clock: Clock,
) -> PendingChargebackTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingChargebackTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingChargebackTemplateCoordinator:
    """Moves pending chargeback templates through their life cycle and keeps a journal of what it did."""

    store: PendingChargebackTemplateStore
    validator: PendingChargebackTemplateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending chargeback template {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingChargebackTemplateStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending chargeback template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingChargebackTemplateStatus.WITHDRAWN)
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


def new_pending_chargeback_template_coordinator(
    store: PendingChargebackTemplateStore,
    clock: Clock,
) -> PendingChargebackTemplateCoordinator:
    return PendingChargebackTemplateCoordinator(
        store=store,
        validator=default_pending_chargeback_template_validator(),
        clock=clock,
        journal=[],
    )


def probe_pending_chargeback_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-chargeback-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_pending_chargeback_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
