"""Manual access request notices: the record, its validation rules, stores, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.baseline.purpose_baseline import PurposeBaseline
from acme_data.domains.governance.purpose.baseline.purpose_preference import classify_purpose_preference
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ManualAccessRequestNoticeStatus(StrEnum):
    """Where a manual access request notice is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualAccessRequestNotice:
    """One manual access request notice, with what the planners need to act on it."""

    code: str
    name: str
    discount: float
    source: str
    unit: str
    region: str
    status: ManualAccessRequestNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualAccessRequestNoticeStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualAccessRequestNoticeStatus) -> bool:
        match self.status:
            case ManualAccessRequestNoticeStatus.PROPOSED:
                return next_ == ManualAccessRequestNoticeStatus.WITHDRAWN
            case ManualAccessRequestNoticeStatus.APPROVED:
                match next_:
                    case ManualAccessRequestNoticeStatus.REJECTED | ManualAccessRequestNoticeStatus.WITHDRAWN:
                        return True
                return False
            case ManualAccessRequestNoticeStatus.REJECTED:
                return next_ == ManualAccessRequestNoticeStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualAccessRequestNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual access request notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual access request notice'} {self.code}"

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> ManualAccessRequestNotice:
        return ManualAccessRequestNotice(
            code=self.code,
            name=self.name,
            discount=self.discount,
            source=self.source,
            unit=self.unit,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_manual_access_request_notice(code: str, name: str) -> ManualAccessRequestNotice:
    """Starts a manual access request notice in status proposed."""
    return ManualAccessRequestNotice(
        code=code,
        name=name,
        discount=0.0,
        source="",
        unit="",
        region="",
        status=ManualAccessRequestNoticeStatus.PROPOSED,
    )


class ManualAccessRequestNoticeRule(Protocol):
    """A rule a manual access request notice must pass. Check returns its problems, or none."""

    def check(self, item: ManualAccessRequestNotice) -> list[str]: ...


@dataclass
class ManualAccessRequestNoticeSourceLengthRule:
    max_length: int

    def check(self, item: ManualAccessRequestNotice) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualAccessRequestNoticeRequiredUnitRule:
    message: str

    def check(self, item: ManualAccessRequestNotice) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualAccessRequestNoticeRequiredNameRule:
    message: str

    def check(self, item: ManualAccessRequestNotice) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualAccessRequestNoticeValidator:
    """Runs every rule of a manual access request notice."""

    rules: list[ManualAccessRequestNoticeRule]

    def validate(self, item: ManualAccessRequestNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualAccessRequestNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualAccessRequestNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_access_request_notice_validator() -> ManualAccessRequestNoticeValidator:
    return ManualAccessRequestNoticeValidator(
        rules=[ManualAccessRequestNoticeSourceLengthRule(max_length=3600), ManualAccessRequestNoticeRequiredUnitRule(message="manual access request notice needs an entry"), ManualAccessRequestNoticeRequiredNameRule(message="manual access request notice needs an entry")],
    )


class ManualAccessRequestNoticeStore(Protocol):
    """Keeps manual access request notices by code."""

    def find(self, code: str) -> ManualAccessRequestNotice | None: ...

    def save(self, item: ManualAccessRequestNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualAccessRequestNotice]: ...


@dataclass
class MemoryManualAccessRequestNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualAccessRequestNotice]
    order: list[str]

    def find(self, code: str) -> ManualAccessRequestNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualAccessRequestNotice) -> None:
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

    def list(self) -> list[ManualAccessRequestNotice]:
        out: list[ManualAccessRequestNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_access_request_notice_store() -> ManualAccessRequestNoticeStore:
    return MemoryManualAccessRequestNoticeStore(items={}, order=[])


@dataclass
class CachedManualAccessRequestNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualAccessRequestNoticeStore
    entries: dict[str, ManualAccessRequestNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualAccessRequestNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualAccessRequestNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualAccessRequestNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualAccessRequestNotice]:
        return self.inner.list()


def new_cached_manual_access_request_notice_store(
    inner: MemoryManualAccessRequestNoticeStore,
    ttl: int,
    clock: Clock,
) -> ManualAccessRequestNoticeStore:
    return CachedManualAccessRequestNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualAccessRequestNoticeQuery:
    """Selects manual access request notices. Empty fields match all."""

    source: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualAccessRequestNotice) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualAccessRequestNotice]) -> list[ManualAccessRequestNotice]:
        matched: list[ManualAccessRequestNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_access_request_notices(
    store: ManualAccessRequestNoticeStore,
    query: ManualAccessRequestNoticeQuery,
) -> list[ManualAccessRequestNotice]:
    return query.apply(store.list())


@dataclass
class ManualAccessRequestNoticeCoordinator:
    """Moves manual access request notices through their life cycle and keeps a journal of what it did."""

    store: ManualAccessRequestNoticeStore
    validator: ManualAccessRequestNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual access request notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualAccessRequestNoticeStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual access request notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualAccessRequestNoticeStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_manual_access_request_notice_coordinator(
    store: ManualAccessRequestNoticeStore,
    clock: Clock,
) -> ManualAccessRequestNoticeCoordinator:
    return ManualAccessRequestNoticeCoordinator(
        store=store,
        validator=default_manual_access_request_notice_validator(),
        clock=clock,
        journal=[],
    )


def manual_access_request_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_access_request_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21142.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21142.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_manual_access_request_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_manual_access_request_notice_code(code: str) -> str:
    """Puts a manual access request notice code in its canonical MARN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MARN-"):
        return clean
    return f"MARN-{clean.replace(' ', '-')}"


def summarize_purpose_baselines_for_notice(items: list[PurposeBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_manual_access_request_notices_from_baseline(
    items: list[PurposeBaseline],
) -> list[ManualAccessRequestNotice]:
    out: list[ManualAccessRequestNotice] = []
    for item in items:
        derived = new_manual_access_request_notice(item.code + "-next", item.label())
        out.append(derived)
    return out


def assign_manual_access_request_notice(item: ManualAccessRequestNotice) -> str:
    return classify_purpose_preference(item.measured_value())
