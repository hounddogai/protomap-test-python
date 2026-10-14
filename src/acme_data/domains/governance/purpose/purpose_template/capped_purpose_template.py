"""Capped purpose templates: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class CappedPurposeTemplateStatus(StrEnum):
    """Where a capped purpose template is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedPurposeTemplate:
    """A capped purpose template as the purpose team keeps it."""

    code: str
    label: str
    owner_id: str
    pinned: bool
    version: int
    expires_at: int
    status: CappedPurposeTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedPurposeTemplateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedPurposeTemplateStatus) -> bool:
        match self.status:
            case CappedPurposeTemplateStatus.PROPOSED:
                match next_:
                    case CappedPurposeTemplateStatus.WITHDRAWN:
                        return True
                return False
            case CappedPurposeTemplateStatus.APPROVED:
                return next_ == CappedPurposeTemplateStatus.REJECTED
            case CappedPurposeTemplateStatus.REJECTED:
                return next_ == CappedPurposeTemplateStatus.WITHDRAWN
        return False

    def move_to(self, next_: CappedPurposeTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped purpose template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_value(self) -> float:
        return round(float(self.expires_at) + float(self.version), 2)

    def copy(self) -> CappedPurposeTemplate:
        return CappedPurposeTemplate(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            pinned=self.pinned,
            version=self.version,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_purpose_template(code: str, label: str) -> CappedPurposeTemplate:
    """Starts a capped purpose template in status proposed."""
    return CappedPurposeTemplate(
        code=code,
        label=label,
        owner_id="",
        pinned=False,
        version=0,
        expires_at=0,
        status=CappedPurposeTemplateStatus.PROPOSED,
    )


class CappedPurposeTemplateRule(Protocol):
    """A rule a capped purpose template must pass. Check returns its problems, or none."""

    def check(self, item: CappedPurposeTemplate) -> list[str]: ...


@dataclass
class CappedPurposeTemplateRequiredLabelRule:
    message: str

    def check(self, item: CappedPurposeTemplate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedPurposeTemplateVersionRangeRule:
    min: int
    max: int

    def check(self, item: CappedPurposeTemplate) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class CappedPurposeTemplateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedPurposeTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class CappedPurposeTemplateLabelLengthRule:
    max_length: int

    def check(self, item: CappedPurposeTemplate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedPurposeTemplateValidator:
    """Runs every rule of a capped purpose template."""

    rules: list[CappedPurposeTemplateRule]

    def validate(self, item: CappedPurposeTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedPurposeTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedPurposeTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_purpose_template_validator() -> CappedPurposeTemplateValidator:
    return CappedPurposeTemplateValidator(
        rules=[CappedPurposeTemplateRequiredLabelRule(message="capped purpose template needs a value"), CappedPurposeTemplateVersionRangeRule(min=16, max=86400), CappedPurposeTemplateAllowedCodeRule(allowed=["primary", "weighted", "strict"]), CappedPurposeTemplateLabelLengthRule(max_length=86400)],
    )


class CappedPurposeTemplateStore(Protocol):
    """Keeps capped purpose templates by code."""

    def find(self, code: str) -> CappedPurposeTemplate | None: ...

    def save(self, item: CappedPurposeTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedPurposeTemplate]: ...


@dataclass
class MemoryCappedPurposeTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedPurposeTemplate]
    order: list[str]

    def find(self, code: str) -> CappedPurposeTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedPurposeTemplate) -> None:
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

    def list(self) -> list[CappedPurposeTemplate]:
        out: list[CappedPurposeTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_purpose_template_store() -> CappedPurposeTemplateStore:
    return MemoryCappedPurposeTemplateStore(items={}, order=[])


@dataclass
class CachedCappedPurposeTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedPurposeTemplateStore
    entries: dict[str, CappedPurposeTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedPurposeTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedPurposeTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedPurposeTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedPurposeTemplate]:
        return self.inner.list()


def new_cached_capped_purpose_template_store(
    inner: MemoryCappedPurposeTemplateStore,
    ttl: int,
    clock: Clock,
) -> CappedPurposeTemplateStore:
    return CachedCappedPurposeTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedPurposeTemplateQuery:
    """Selects capped purpose templates. Empty fields match all."""

    label: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedPurposeTemplate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedPurposeTemplate]) -> list[CappedPurposeTemplate]:
        matched: list[CappedPurposeTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_purpose_templates(
    store: CappedPurposeTemplateStore,
    query: CappedPurposeTemplateQuery,
) -> list[CappedPurposeTemplate]:
    return query.apply(store.list())


@dataclass
class CappedPurposeTemplateDesk:
    """Moves capped purpose templates through their life cycle and keeps a journal of what it did."""

    store: CappedPurposeTemplateStore
    validator: CappedPurposeTemplateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped purpose template {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedPurposeTemplateStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped purpose template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedPurposeTemplateStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_purpose_template_desk(store: CappedPurposeTemplateStore, clock: Clock) -> CappedPurposeTemplateDesk:
    return CappedPurposeTemplateDesk(
        store=store,
        validator=default_capped_purpose_template_validator(),
        clock=clock,
        journal=[],
    )


def normalize_capped_purpose_template_code(code: str) -> str:
    """Puts a capped purpose template code in its canonical CPT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CPT-"):
        return clean
    return f"CPT-{clean.replace(' ', '-')}"


def capped_purpose_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44732.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44732.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_capped_purpose_template(score: float) -> str:
    """Names the band a capped purpose template score falls in."""
    if score < 13.4:
        return "critical"
    if score < 31.6:
        return "elevated"
    if score < 64.1:
        return "medium"
    return "watch"
