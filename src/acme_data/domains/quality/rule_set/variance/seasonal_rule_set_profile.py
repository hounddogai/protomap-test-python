"""Seasonal rule set profiles: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.agreement.quarantine_record import (
    QuarantineRecord,
    normalize_quarantine_record_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalRuleSetProfileStatus(StrEnum):
    """Where a seasonal rule set profile is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalRuleSetProfile:
    """One seasonal rule set profile, with what the planners need to act on it."""

    code: str
    title: str
    freshness_hours: int
    region: str
    row_count: int
    retries: int
    contact_email: str
    weight: float
    status: SeasonalRuleSetProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalRuleSetProfileStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalRuleSetProfileStatus) -> bool:
        match self.status:
            case SeasonalRuleSetProfileStatus.DRAFT:
                return next_ == SeasonalRuleSetProfileStatus.ACTIVE or next_ == SeasonalRuleSetProfileStatus.SUSPENDED
            case SeasonalRuleSetProfileStatus.PENDING:
                match next_:
                    case SeasonalRuleSetProfileStatus.ACTIVE | SeasonalRuleSetProfileStatus.SUSPENDED:
                        return True
                return False
            case SeasonalRuleSetProfileStatus.ACTIVE:
                return next_ == SeasonalRuleSetProfileStatus.SUSPENDED
            case SeasonalRuleSetProfileStatus.SUSPENDED:
                match next_:
                    case SeasonalRuleSetProfileStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalRuleSetProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal rule set profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_volume(self) -> float:
        return round(float(self.row_count) + float(self.retries), 2)

    def copy(self) -> SeasonalRuleSetProfile:
        return SeasonalRuleSetProfile(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            region=self.region,
            row_count=self.row_count,
            retries=self.retries,
            contact_email=self.contact_email,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_rule_set_profile(code: str, title: str) -> SeasonalRuleSetProfile:
    """Starts a seasonal rule set profile in status draft."""
    return SeasonalRuleSetProfile(
        code=code,
        title=title,
        freshness_hours=0,
        region="",
        row_count=0,
        retries=0,
        contact_email="",
        weight=0.0,
        status=SeasonalRuleSetProfileStatus.DRAFT,
    )


class SeasonalRuleSetProfileRule(Protocol):
    """A rule a seasonal rule set profile must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalRuleSetProfile) -> list[str]: ...


@dataclass
class SeasonalRuleSetProfileFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalRuleSetProfile) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalRuleSetProfileCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalRuleSetProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalRuleSetProfileContactEmailLengthRule:
    max_length: int

    def check(self, item: SeasonalRuleSetProfile) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalRuleSetProfileValidator:
    """Runs every rule of a seasonal rule set profile."""

    rules: list[SeasonalRuleSetProfileRule]

    def validate(self, item: SeasonalRuleSetProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalRuleSetProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalRuleSetProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_rule_set_profile_validator() -> SeasonalRuleSetProfileValidator:
    return SeasonalRuleSetProfileValidator(
        rules=[SeasonalRuleSetProfileFreshnessHoursRangeRule(min=80, max=255), SeasonalRuleSetProfileCodePrefixRule(prefix="Q"), SeasonalRuleSetProfileContactEmailLengthRule(max_length=3600)],
    )


class SeasonalRuleSetProfileStore(Protocol):
    """Keeps seasonal rule set profiles by code."""

    def find(self, code: str) -> SeasonalRuleSetProfile | None: ...

    def save(self, item: SeasonalRuleSetProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalRuleSetProfile]: ...


@dataclass
class MemorySeasonalRuleSetProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalRuleSetProfile]
    order: list[str]

    def find(self, code: str) -> SeasonalRuleSetProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalRuleSetProfile) -> None:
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

    def list(self) -> list[SeasonalRuleSetProfile]:
        out: list[SeasonalRuleSetProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_rule_set_profile_store() -> SeasonalRuleSetProfileStore:
    return MemorySeasonalRuleSetProfileStore(items={}, order=[])


@dataclass
class CachedSeasonalRuleSetProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalRuleSetProfileStore
    entries: dict[str, SeasonalRuleSetProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalRuleSetProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalRuleSetProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalRuleSetProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalRuleSetProfile]:
        return self.inner.list()


def new_cached_seasonal_rule_set_profile_store(
    inner: MemorySeasonalRuleSetProfileStore,
    ttl: int,
    clock: Clock,
) -> SeasonalRuleSetProfileStore:
    return CachedSeasonalRuleSetProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalRuleSetProfileQuery:
    """Selects seasonal rule set profiles. Empty fields match all."""

    region: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalRuleSetProfile) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalRuleSetProfile]) -> list[SeasonalRuleSetProfile]:
        matched: list[SeasonalRuleSetProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_rule_set_profiles(
    store: SeasonalRuleSetProfileStore,
    query: SeasonalRuleSetProfileQuery,
) -> list[SeasonalRuleSetProfile]:
    return query.apply(store.list())


@dataclass
class SeasonalRuleSetProfileView:
    """How screens and exports show a seasonal rule set profile."""

    code: str
    title: str
    freshness_hours: str
    region: str
    row_count: str
    retries: str
    contact_email: str
    weight_text: str
    status_label: str


def to_seasonal_rule_set_profile_view(item: SeasonalRuleSetProfile) -> SeasonalRuleSetProfileView:
    return SeasonalRuleSetProfileView(
        code=item.code,
        title=item.title,
        freshness_hours=str(item.freshness_hours),
        region=truncate(item.region, 64),
        row_count=str(item.row_count),
        retries=str(item.retries),
        contact_email=truncate(item.contact_email, 64),
        weight_text=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_rule_set_profile_views(items: list[SeasonalRuleSetProfile]) -> list[SeasonalRuleSetProfileView]:
    views: list[SeasonalRuleSetProfileView] = []
    for item in items:
        views.append(to_seasonal_rule_set_profile_view(item))
    return views


def sum_seasonal_rule_set_profile_view(view: SeasonalRuleSetProfileView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_row_count = int(view.row_count)
    parsed_retries = int(view.retries)
    return float(parsed_freshness_hours) + float(parsed_row_count) + float(parsed_retries)


@dataclass
class SeasonalRuleSetProfileReport:
    """Totals of seasonal rule set profiles by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_seasonal_rule_set_profile_report(
    title: str,
    items: list[SeasonalRuleSetProfile],
    clock: Clock,
) -> SeasonalRuleSetProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalRuleSetProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalRuleSetProfileService:
    """Moves seasonal rule set profiles through their life cycle and keeps a journal of what it did."""

    store: SeasonalRuleSetProfileStore
    validator: SeasonalRuleSetProfileValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal rule set profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalRuleSetProfileStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal rule set profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalRuleSetProfileStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_seasonal_rule_set_profile_service(
    store: SeasonalRuleSetProfileStore,
    clock: Clock,
) -> SeasonalRuleSetProfileService:
    return SeasonalRuleSetProfileService(
        store=store,
        validator=default_seasonal_rule_set_profile_validator(),
        clock=clock,
        journal=[],
    )


def merge_seasonal_rule_set_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_seasonal_rule_set_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-rule-set-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_seasonal_rule_set_profile_code(code: str) -> str:
    """Puts a seasonal rule set profile code in its canonical SRSP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRSP-"):
        return clean
    return f"SRSP-{clean.replace(' ', '-')}"


def seasonal_rule_set_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_quarantine_records_for_profile(items: list[QuarantineRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_seasonal_rule_set_profiles_from_record(items: list[QuarantineRecord]) -> list[SeasonalRuleSetProfile]:
    out: list[SeasonalRuleSetProfile] = []
    for item in items:
        derived = new_seasonal_rule_set_profile(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def balance_seasonal_rule_set_profile(item: SeasonalRuleSetProfile) -> str:
    return normalize_quarantine_record_code(item.code)
