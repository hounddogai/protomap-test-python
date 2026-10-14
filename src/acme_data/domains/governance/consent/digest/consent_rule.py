"""Consent rules: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.schedule.access_request_record import (
    classify_access_request_record,
)
from acme_data.domains.governance.access_request.schedule.legacy_access_request_review import (
    LegacyAccessRequestReview,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsentRuleStatus(StrEnum):
    """Where a consent rule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConsentRule:
    """A consent rule. Its code is unique within a tenant."""

    code: str
    title: str
    job_id: str
    tags: list[str]
    null_ratio: float
    attempts: int
    channel: str
    contact_email: str
    visible: bool
    status: ConsentRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentRuleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConsentRuleStatus) -> bool:
        match self.status:
            case ConsentRuleStatus.DRAFT:
                match next_:
                    case ConsentRuleStatus.ACTIVE:
                        return True
                return False
            case ConsentRuleStatus.PENDING:
                match next_:
                    case ConsentRuleStatus.ACTIVE:
                        return True
                return False
            case ConsentRuleStatus.ACTIVE:
                match next_:
                    case ConsentRuleStatus.SUSPENDED:
                        return True
                return False
            case ConsentRuleStatus.SUSPENDED:
                return next_ == ConsentRuleStatus.CLOSED
        return False

    def move_to(self, next_: ConsentRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(float(self.attempts) + self.null_ratio, 2)

    def copy(self) -> ConsentRule:
        return ConsentRule(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            tags=self.tags,
            null_ratio=self.null_ratio,
            attempts=self.attempts,
            channel=self.channel,
            contact_email=self.contact_email,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_consent_rule(code: str, title: str) -> ConsentRule:
    """Starts a consent rule in status draft."""
    return ConsentRule(
        code=code,
        title=title,
        job_id="",
        tags=[],
        null_ratio=0.0,
        attempts=0,
        channel="",
        contact_email="",
        visible=False,
        status=ConsentRuleStatus.DRAFT,
    )


class ConsentRuleRule(Protocol):
    """A rule a consent rule must pass. Check returns its problems, or none."""

    def check(self, item: ConsentRule) -> list[str]: ...


@dataclass
class ConsentRuleRequiredChannelRule:
    message: str

    def check(self, item: ConsentRule) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentRuleTitleLengthRule:
    max_length: int

    def check(self, item: ConsentRule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentRuleRequiredTitleRule:
    message: str

    def check(self, item: ConsentRule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentRuleCodeLengthRule:
    max_length: int

    def check(self, item: ConsentRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentRuleValidator:
    """Runs every rule of a consent rule."""

    rules: list[ConsentRuleRule]

    def validate(self, item: ConsentRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_rule_validator() -> ConsentRuleValidator:
    return ConsentRuleValidator(
        rules=[ConsentRuleRequiredChannelRule(message="consent rule needs this field"), ConsentRuleTitleLengthRule(max_length=3600), ConsentRuleRequiredTitleRule(message="consent rule needs an entry"), ConsentRuleCodeLengthRule(max_length=86400)],
    )


class ConsentRuleStore(Protocol):
    """Keeps consent rules by code."""

    def find(self, code: str) -> ConsentRule | None: ...

    def save(self, item: ConsentRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentRule]: ...


@dataclass
class MemoryConsentRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentRule]
    order: list[str]

    def find(self, code: str) -> ConsentRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentRule) -> None:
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

    def list(self) -> list[ConsentRule]:
        out: list[ConsentRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_rule_store() -> ConsentRuleStore:
    return MemoryConsentRuleStore(items={}, order=[])


@dataclass
class CachedConsentRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentRuleStore
    entries: dict[str, ConsentRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentRule]:
        return self.inner.list()


def new_cached_consent_rule_store(inner: MemoryConsentRuleStore, ttl: int, clock: Clock) -> ConsentRuleStore:
    return CachedConsentRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentRuleQuery:
    """Selects consent rules. Empty fields match all."""

    channel: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentRule) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentRule]) -> list[ConsentRule]:
        matched: list[ConsentRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_rules(store: ConsentRuleStore, query: ConsentRuleQuery) -> list[ConsentRule]:
    return query.apply(store.list())


@dataclass
class ConsentRuleView:
    """How screens and exports show a consent rule."""

    code: str
    title: str
    job_id: str
    null_ratio: str
    attempts: str
    channel: str
    contact_email_text: str
    visible: str
    status_label: str


def to_consent_rule_view(item: ConsentRule) -> ConsentRuleView:
    return ConsentRuleView(
        code=item.code,
        title=truncate(item.title, 120),
        job_id=truncate(item.job_id, 120),
        null_ratio=format(item.null_ratio, ".2f"),
        attempts=str(item.attempts),
        channel=truncate(item.channel, 80),
        contact_email_text=item.contact_email,
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_consent_rule_views(items: list[ConsentRule]) -> list[ConsentRuleView]:
    views: list[ConsentRuleView] = []
    for item in items:
        views.append(to_consent_rule_view(item))
    return views


def sum_consent_rule_view(view: ConsentRuleView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_attempts = int(view.attempts)
    return parsed_null_ratio + float(parsed_attempts)


@dataclass
class ConsentRuleReport:
    """Totals of consent rules by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_consent_rule_report(title: str, items: list[ConsentRule], clock: Clock) -> ConsentRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return ConsentRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConsentRuleCoordinator:
    """Moves consent rules through their life cycle and keeps a journal of what it did."""

    store: ConsentRuleStore
    validator: ConsentRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsentRuleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsentRuleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_consent_rule_coordinator(store: ConsentRuleStore, clock: Clock) -> ConsentRuleCoordinator:
    return ConsentRuleCoordinator(store=store, validator=default_consent_rule_validator(), clock=clock, journal=[])


def merge_consent_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def consent_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93023.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93023.0:
            break
        spent += amount
        accepted += 1
    return accepted


def consent_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_consent_rule_code(code: str) -> str:
    """Puts a consent rule code in its canonical CR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CR-"):
        return clean
    return f"CR-{clean.replace(' ', '-')}"


def summarize_legacy_access_request_reviews_for_rule(items: list[LegacyAccessRequestReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_consent_rules_from_review(items: list[LegacyAccessRequestReview]) -> list[ConsentRule]:
    out: list[ConsentRule] = []
    for item in items:
        derived = new_consent_rule(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_consent_rule(item: ConsentRule) -> str:
    return classify_access_request_record(item.projected_value())
