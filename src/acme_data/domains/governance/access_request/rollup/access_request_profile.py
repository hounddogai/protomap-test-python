"""Access request profiles: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AccessRequestProfileStatus(StrEnum):
    """Where a access request profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AccessRequestProfile:
    """A access request profile. Its code is unique within a tenant."""

    code: str
    label: str
    checksum: str
    cost: float
    maximum: float
    owner_id: str
    active: bool
    locale: str
    limit: int
    created_at: int
    status: AccessRequestProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AccessRequestProfileStatus) -> bool:
        match self.status:
            case AccessRequestProfileStatus.PROPOSED:
                return next_ == AccessRequestProfileStatus.REJECTED or next_ == AccessRequestProfileStatus.WITHDRAWN
            case AccessRequestProfileStatus.APPROVED:
                match next_:
                    case AccessRequestProfileStatus.WITHDRAWN:
                        return True
                return False
            case AccessRequestProfileStatus.REJECTED:
                return next_ == AccessRequestProfileStatus.WITHDRAWN
        return False

    def move_to(self, next_: AccessRequestProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_value(self) -> float:
        return round(float(self.limit) + float(self.created_at), 2)

    def copy(self) -> AccessRequestProfile:
        return AccessRequestProfile(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            cost=self.cost,
            maximum=self.maximum,
            owner_id=self.owner_id,
            active=self.active,
            locale=self.locale,
            limit=self.limit,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_access_request_profile(code: str, label: str) -> AccessRequestProfile:
    """Starts a access request profile in status proposed."""
    return AccessRequestProfile(
        code=code,
        label=label,
        checksum="",
        cost=0.0,
        maximum=0.0,
        owner_id="",
        active=False,
        locale="",
        limit=0,
        created_at=0,
        status=AccessRequestProfileStatus.PROPOSED,
    )


class AccessRequestProfileRule(Protocol):
    """A rule a access request profile must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestProfile) -> list[str]: ...


@dataclass
class AccessRequestProfileOwnerIdLengthRule:
    max_length: int

    def check(self, item: AccessRequestProfile) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestProfileLimitRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestProfile) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestProfileCodePrefixRule:
    prefix: str

    def check(self, item: AccessRequestProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AccessRequestProfileChecksumLengthRule:
    max_length: int

    def check(self, item: AccessRequestProfile) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestProfileValidator:
    """Runs every rule of a access request profile."""

    rules: list[AccessRequestProfileRule]

    def validate(self, item: AccessRequestProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AccessRequestProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_profile_validator() -> AccessRequestProfileValidator:
    return AccessRequestProfileValidator(
        rules=[AccessRequestProfileOwnerIdLengthRule(max_length=80), AccessRequestProfileLimitRangeRule(min=120, max=255), AccessRequestProfileCodePrefixRule(prefix="ACM"), AccessRequestProfileChecksumLengthRule(max_length=3600)],
    )


class AccessRequestProfileStore(Protocol):
    """Keeps access request profiles by code."""

    def find(self, code: str) -> AccessRequestProfile | None: ...

    def save(self, item: AccessRequestProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestProfile]: ...


@dataclass
class MemoryAccessRequestProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestProfile]
    order: list[str]

    def find(self, code: str) -> AccessRequestProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestProfile) -> None:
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

    def list(self) -> list[AccessRequestProfile]:
        out: list[AccessRequestProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_profile_store() -> AccessRequestProfileStore:
    return MemoryAccessRequestProfileStore(items={}, order=[])


@dataclass
class CachedAccessRequestProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestProfileStore
    entries: dict[str, AccessRequestProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestProfile]:
        return self.inner.list()


def new_cached_access_request_profile_store(
    inner: MemoryAccessRequestProfileStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestProfileStore:
    return CachedAccessRequestProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestProfileQuery:
    """Selects access request profiles. Empty fields match all."""

    locale: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestProfile) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestProfile]) -> list[AccessRequestProfile]:
        matched: list[AccessRequestProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_profiles(
    store: AccessRequestProfileStore,
    query: AccessRequestProfileQuery,
) -> list[AccessRequestProfile]:
    return query.apply(store.list())


@dataclass
class AccessRequestProfileReport:
    """Totals of access request profiles by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_access_request_profile_report(
    title: str,
    items: list[AccessRequestProfile],
    clock: Clock,
) -> AccessRequestProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return AccessRequestProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AccessRequestProfileManager:
    """Moves access request profiles through their life cycle and keeps a journal of what it did."""

    store: AccessRequestProfileStore
    validator: AccessRequestProfileValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(AccessRequestProfileStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AccessRequestProfileStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_access_request_profile_manager(
    store: AccessRequestProfileStore,
    clock: Clock,
) -> AccessRequestProfileManager:
    return AccessRequestProfileManager(
        store=store,
        validator=default_access_request_profile_validator(),
        clock=clock,
        journal=[],
    )


def classify_access_request_profile(score: float) -> str:
    """Names the band a access request profile score falls in."""
    if score < 10.9:
        return "high"
    if score < 18.3:
        return "elevated"
    if score < 77.8:
        return "critical"
    if score < 86.8:
        return "ok"
    return "watch"


def access_request_profile_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_access_request_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def access_request_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23275.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23275.0:
            break
        spent += amount
        accepted += 1
    return accepted
