"""Scheduled glossary term digests: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ScheduledGlossaryTermDigestStatus(StrEnum):
    """Where a scheduled glossary term digest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledGlossaryTermDigest:
    """A scheduled glossary term digest. Its code is unique within a tenant."""

    code: str
    label: str
    title: str
    locale: str
    name: str
    cost: float
    notes: str
    revision: int
    external_ref: str
    status: ScheduledGlossaryTermDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledGlossaryTermDigestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledGlossaryTermDigestStatus) -> bool:
        match self.status:
            case ScheduledGlossaryTermDigestStatus.REQUESTED:
                return next_ == ScheduledGlossaryTermDigestStatus.REVOKED or next_ == ScheduledGlossaryTermDigestStatus.EXPIRED
            case ScheduledGlossaryTermDigestStatus.GRANTED:
                match next_:
                    case ScheduledGlossaryTermDigestStatus.EXPIRED:
                        return True
                return False
            case ScheduledGlossaryTermDigestStatus.REVOKED:
                match next_:
                    case ScheduledGlossaryTermDigestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledGlossaryTermDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled glossary term digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'scheduled glossary term digest'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.revision) * self.cost, 2)

    def copy(self) -> ScheduledGlossaryTermDigest:
        return ScheduledGlossaryTermDigest(
            code=self.code,
            label=self.label,
            title=self.title,
            locale=self.locale,
            name=self.name,
            cost=self.cost,
            notes=self.notes,
            revision=self.revision,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_scheduled_glossary_term_digest(code: str, label: str) -> ScheduledGlossaryTermDigest:
    """Starts a scheduled glossary term digest in status requested."""
    return ScheduledGlossaryTermDigest(
        code=code,
        label=label,
        title="",
        locale="",
        name="",
        cost=0.0,
        notes="",
        revision=0,
        external_ref="",
        status=ScheduledGlossaryTermDigestStatus.REQUESTED,
    )


class ScheduledGlossaryTermDigestRule(Protocol):
    """A rule a scheduled glossary term digest must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledGlossaryTermDigest) -> list[str]: ...


@dataclass
class ScheduledGlossaryTermDigestRequiredLabelRule:
    message: str

    def check(self, item: ScheduledGlossaryTermDigest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledGlossaryTermDigestCostRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledGlossaryTermDigest) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class ScheduledGlossaryTermDigestRequiredCodeRule:
    message: str

    def check(self, item: ScheduledGlossaryTermDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledGlossaryTermDigestRequiredLocaleRule:
    message: str

    def check(self, item: ScheduledGlossaryTermDigest) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledGlossaryTermDigestValidator:
    """Runs every rule of a scheduled glossary term digest."""

    rules: list[ScheduledGlossaryTermDigestRule]

    def validate(self, item: ScheduledGlossaryTermDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledGlossaryTermDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledGlossaryTermDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_glossary_term_digest_validator() -> ScheduledGlossaryTermDigestValidator:
    return ScheduledGlossaryTermDigestValidator(
        rules=[ScheduledGlossaryTermDigestRequiredLabelRule(message="scheduled glossary term digest needs this field"), ScheduledGlossaryTermDigestCostRangeRule(min=9.8, max=404.7), ScheduledGlossaryTermDigestRequiredCodeRule(message="scheduled glossary term digest needs this field"), ScheduledGlossaryTermDigestRequiredLocaleRule(message="scheduled glossary term digest needs a value")],
    )


class ScheduledGlossaryTermDigestStore(Protocol):
    """Keeps scheduled glossary term digests by code."""

    def find(self, code: str) -> ScheduledGlossaryTermDigest | None: ...

    def save(self, item: ScheduledGlossaryTermDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledGlossaryTermDigest]: ...


@dataclass
class MemoryScheduledGlossaryTermDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledGlossaryTermDigest]
    order: list[str]

    def find(self, code: str) -> ScheduledGlossaryTermDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledGlossaryTermDigest) -> None:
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

    def list(self) -> list[ScheduledGlossaryTermDigest]:
        out: list[ScheduledGlossaryTermDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_glossary_term_digest_store() -> ScheduledGlossaryTermDigestStore:
    return MemoryScheduledGlossaryTermDigestStore(items={}, order=[])


@dataclass
class CachedScheduledGlossaryTermDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledGlossaryTermDigestStore
    entries: dict[str, ScheduledGlossaryTermDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledGlossaryTermDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledGlossaryTermDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledGlossaryTermDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledGlossaryTermDigest]:
        return self.inner.list()


def new_cached_scheduled_glossary_term_digest_store(
    inner: MemoryScheduledGlossaryTermDigestStore,
    ttl: int,
    clock: Clock,
) -> ScheduledGlossaryTermDigestStore:
    return CachedScheduledGlossaryTermDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledGlossaryTermDigestQuery:
    """Selects scheduled glossary term digests. Empty fields match all."""

    locale: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledGlossaryTermDigest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledGlossaryTermDigest]) -> list[ScheduledGlossaryTermDigest]:
        matched: list[ScheduledGlossaryTermDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_glossary_term_digests(
    store: ScheduledGlossaryTermDigestStore,
    query: ScheduledGlossaryTermDigestQuery,
) -> list[ScheduledGlossaryTermDigest]:
    return query.apply(store.list())


@dataclass
class ScheduledGlossaryTermDigestView:
    """How screens and exports show a scheduled glossary term digest."""

    code: str
    label: str
    title_text: str
    locale: str
    name: str
    cost_text: str
    notes: str
    revision: str
    external_ref: str
    status_label: str


def to_scheduled_glossary_term_digest_view(item: ScheduledGlossaryTermDigest) -> ScheduledGlossaryTermDigestView:
    return ScheduledGlossaryTermDigestView(
        code=item.code,
        label=truncate(item.label, 120),
        title_text=item.title,
        locale=item.locale,
        name=truncate(item.name, 40),
        cost_text=format(item.cost, ".2f"),
        notes=item.notes,
        revision=str(item.revision),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_glossary_term_digest_views(
    items: list[ScheduledGlossaryTermDigest],
) -> list[ScheduledGlossaryTermDigestView]:
    views: list[ScheduledGlossaryTermDigestView] = []
    for item in items:
        views.append(to_scheduled_glossary_term_digest_view(item))
    return views


def sum_scheduled_glossary_term_digest_view(view: ScheduledGlossaryTermDigestView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_revision = int(view.revision)
    return parsed_cost + float(parsed_revision)


@dataclass
class ScheduledGlossaryTermDigestService:
    """Moves scheduled glossary term digests through their life cycle and keeps a journal of what it did."""

    store: ScheduledGlossaryTermDigestStore
    validator: ScheduledGlossaryTermDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled glossary term digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledGlossaryTermDigestStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled glossary term digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledGlossaryTermDigestStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_scheduled_glossary_term_digest_service(
    store: ScheduledGlossaryTermDigestStore,
    clock: Clock,
) -> ScheduledGlossaryTermDigestService:
    return ScheduledGlossaryTermDigestService(
        store=store,
        validator=default_scheduled_glossary_term_digest_validator(),
        clock=clock,
        journal=[],
    )


def scheduled_glossary_term_digest_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def scheduled_glossary_term_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72007.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72007.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_glossary_term_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_scheduled_glossary_term_digest_code(code: str) -> str:
    """Puts a scheduled glossary term digest code in its canonical SGTD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SGTD-"):
        return clean
    return f"SGTD-{clean.replace(' ', '-')}"
