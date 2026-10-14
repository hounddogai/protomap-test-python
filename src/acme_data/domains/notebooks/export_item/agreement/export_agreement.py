"""Export agreements: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.export_record.export_policy import ExportPolicy
from acme_data.domains.notebooks.export_item.export_record.export_tier import normalize_export_tier_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class ExportAgreementStatus(StrEnum):
    """Where a export agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExportAgreement:
    """A export agreement as the export team keeps it."""

    code: str
    name: str
    source: str
    channel: str
    contact_email: str
    grace_days: int
    status: ExportAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExportAgreementStatus) -> bool:
        match self.status:
            case ExportAgreementStatus.NEW:
                return next_ == ExportAgreementStatus.DONE
            case ExportAgreementStatus.QUEUED:
                return next_ == ExportAgreementStatus.FAILED
            case ExportAgreementStatus.RUNNING:
                return next_ == ExportAgreementStatus.DONE or next_ == ExportAgreementStatus.FAILED
            case ExportAgreementStatus.DONE:
                match next_:
                    case ExportAgreementStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ExportAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'export agreement'} {self.code}"

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> ExportAgreement:
        return ExportAgreement(
            code=self.code,
            name=self.name,
            source=self.source,
            channel=self.channel,
            contact_email=self.contact_email,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_export_agreement(code: str, name: str) -> ExportAgreement:
    """Starts a export agreement in status new."""
    return ExportAgreement(
        code=code,
        name=name,
        source="",
        channel="",
        contact_email="",
        grace_days=0,
        status=ExportAgreementStatus.NEW,
    )


class ExportAgreementRule(Protocol):
    """A rule a export agreement must pass. Check returns its problems, or none."""

    def check(self, item: ExportAgreement) -> list[str]: ...


@dataclass
class ExportAgreementChannelLengthRule:
    max_length: int

    def check(self, item: ExportAgreement) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportAgreementRequiredChannelRule:
    message: str

    def check(self, item: ExportAgreement) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportAgreementCodePrefixRule:
    prefix: str

    def check(self, item: ExportAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExportAgreementRequiredSourceRule:
    message: str

    def check(self, item: ExportAgreement) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportAgreementGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ExportAgreement) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class ExportAgreementAllowedSourceRule:
    allowed: list[str]

    def check(self, item: ExportAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is not allowed"]
        return []


@dataclass
class ExportAgreementValidator:
    """Runs every rule of a export agreement."""

    rules: list[ExportAgreementRule]

    def validate(self, item: ExportAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExportAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_agreement_validator() -> ExportAgreementValidator:
    return ExportAgreementValidator(
        rules=[ExportAgreementChannelLengthRule(max_length=3600), ExportAgreementRequiredChannelRule(message="export agreement needs this field"), ExportAgreementCodePrefixRule(prefix="Q"), ExportAgreementRequiredSourceRule(message="export agreement needs an entry"), ExportAgreementGraceDaysRangeRule(min=80, max=255), ExportAgreementAllowedSourceRule(allowed=["pending", "default", "tiered"])],
    )


class ExportAgreementStore(Protocol):
    """Keeps export agreements by code."""

    def find(self, code: str) -> ExportAgreement | None: ...

    def save(self, item: ExportAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportAgreement]: ...


@dataclass
class MemoryExportAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportAgreement]
    order: list[str]

    def find(self, code: str) -> ExportAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportAgreement) -> None:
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

    def list(self) -> list[ExportAgreement]:
        out: list[ExportAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_agreement_store() -> ExportAgreementStore:
    return MemoryExportAgreementStore(items={}, order=[])


@dataclass
class CachedExportAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportAgreementStore
    entries: dict[str, ExportAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportAgreement]:
        return self.inner.list()


def new_cached_export_agreement_store(
    inner: MemoryExportAgreementStore,
    ttl: int,
    clock: Clock,
) -> ExportAgreementStore:
    return CachedExportAgreementStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportAgreementQuery:
    """Selects export agreements. Empty fields match all."""

    source: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportAgreement) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportAgreement]) -> list[ExportAgreement]:
        matched: list[ExportAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_agreements(store: ExportAgreementStore, query: ExportAgreementQuery) -> list[ExportAgreement]:
    return query.apply(store.list())


@dataclass
class ExportAgreementView:
    """How screens and exports show a export agreement."""

    code: str
    name_text: str
    source: str
    channel: str
    contact_email: str
    grace_days: str
    status_label: str


def to_export_agreement_view(item: ExportAgreement) -> ExportAgreementView:
    return ExportAgreementView(
        code=item.code,
        name_text=truncate(item.name, 64),
        source=item.source,
        channel=item.channel,
        contact_email=item.contact_email,
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_export_agreement_views(items: list[ExportAgreement]) -> list[ExportAgreementView]:
    views: list[ExportAgreementView] = []
    for item in items:
        views.append(to_export_agreement_view(item))
    return views


def sum_export_agreement_view(view: ExportAgreementView) -> float:
    parsed_grace_days = int(view.grace_days)
    return float(parsed_grace_days)


@dataclass
class ExportAgreementCoordinator:
    """Moves export agreements through their life cycle and keeps a journal of what it did."""

    store: ExportAgreementStore
    validator: ExportAgreementValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportAgreementStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportAgreementStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_export_agreement_coordinator(store: ExportAgreementStore, clock: Clock) -> ExportAgreementCoordinator:
    return ExportAgreementCoordinator(
        store=store,
        validator=default_export_agreement_validator(),
        clock=clock,
        journal=[],
    )


def export_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1735.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1735.0:
            break
        spent += amount
        accepted += 1
    return accepted


def export_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def merge_export_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def export_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_export_policies_for_agreement(items: list[ExportPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_export_agreements_from_policy(items: list[ExportPolicy]) -> list[ExportAgreement]:
    out: list[ExportAgreement] = []
    for item in items:
        derived = new_export_agreement(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def plan_export_agreement(item: ExportAgreement) -> str:
    return normalize_export_tier_code(item.code)
