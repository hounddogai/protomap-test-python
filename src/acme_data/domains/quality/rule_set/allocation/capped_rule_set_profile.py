"""Capped rule set profiles: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedRuleSetProfileStatus(StrEnum):
    """Where a capped rule set profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedRuleSetProfile:
    """One capped rule set profile, with what the planners need to act on it."""

    code: str
    title: str
    currency: str
    margin: float
    locale: str
    accuracy: float
    checksum: str
    visible: bool
    status: CappedRuleSetProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedRuleSetProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedRuleSetProfileStatus) -> bool:
        match self.status:
            case CappedRuleSetProfileStatus.PROPOSED:
                return next_ == CappedRuleSetProfileStatus.WITHDRAWN
            case CappedRuleSetProfileStatus.APPROVED:
                return next_ == CappedRuleSetProfileStatus.REJECTED or next_ == CappedRuleSetProfileStatus.WITHDRAWN
            case CappedRuleSetProfileStatus.REJECTED:
                match next_:
                    case CappedRuleSetProfileStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CappedRuleSetProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped rule set profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_total(self) -> float:
        return round(self.margin * self.accuracy, 2)

    def copy(self) -> CappedRuleSetProfile:
        return CappedRuleSetProfile(
            code=self.code,
            title=self.title,
            currency=self.currency,
            margin=self.margin,
            locale=self.locale,
            accuracy=self.accuracy,
            checksum=self.checksum,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_capped_rule_set_profile(code: str, title: str) -> CappedRuleSetProfile:
    """Starts a capped rule set profile in status proposed."""
    return CappedRuleSetProfile(
        code=code,
        title=title,
        currency="",
        margin=0.0,
        locale="",
        accuracy=0.0,
        checksum="",
        visible=False,
        status=CappedRuleSetProfileStatus.PROPOSED,
    )


class CappedRuleSetProfileRule(Protocol):
    """A rule a capped rule set profile must pass. Check returns its problems, or none."""

    def check(self, item: CappedRuleSetProfile) -> list[str]: ...


@dataclass
class CappedRuleSetProfileRequiredCurrencyRule:
    message: str

    def check(self, item: CappedRuleSetProfile) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedRuleSetProfileRequiredLocaleRule:
    message: str

    def check(self, item: CappedRuleSetProfile) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedRuleSetProfileMarginRangeRule:
    min: float
    max: float

    def check(self, item: CappedRuleSetProfile) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedRuleSetProfileTitleLengthRule:
    max_length: int

    def check(self, item: CappedRuleSetProfile) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedRuleSetProfileValidator:
    """Runs every rule of a capped rule set profile."""

    rules: list[CappedRuleSetProfileRule]

    def validate(self, item: CappedRuleSetProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedRuleSetProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedRuleSetProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_rule_set_profile_validator() -> CappedRuleSetProfileValidator:
    return CappedRuleSetProfileValidator(
        rules=[CappedRuleSetProfileRequiredCurrencyRule(message="capped rule set profile needs a value"), CappedRuleSetProfileRequiredLocaleRule(message="capped rule set profile needs a value"), CappedRuleSetProfileMarginRangeRule(min=8.3, max=933.9), CappedRuleSetProfileTitleLengthRule(max_length=3600)],
    )


class CappedRuleSetProfileStore(Protocol):
    """Keeps capped rule set profiles by code."""

    def find(self, code: str) -> CappedRuleSetProfile | None: ...

    def save(self, item: CappedRuleSetProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedRuleSetProfile]: ...


@dataclass
class MemoryCappedRuleSetProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedRuleSetProfile]
    order: list[str]

    def find(self, code: str) -> CappedRuleSetProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedRuleSetProfile) -> None:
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

    def list(self) -> list[CappedRuleSetProfile]:
        out: list[CappedRuleSetProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_rule_set_profile_store() -> CappedRuleSetProfileStore:
    return MemoryCappedRuleSetProfileStore(items={}, order=[])


@dataclass
class CachedCappedRuleSetProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedRuleSetProfileStore
    entries: dict[str, CappedRuleSetProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedRuleSetProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedRuleSetProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedRuleSetProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedRuleSetProfile]:
        return self.inner.list()


def new_cached_capped_rule_set_profile_store(
    inner: MemoryCappedRuleSetProfileStore,
    ttl: int,
    clock: Clock,
) -> CappedRuleSetProfileStore:
    return CachedCappedRuleSetProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedRuleSetProfileQuery:
    """Selects capped rule set profiles. Empty fields match all."""

    locale: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedRuleSetProfile) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedRuleSetProfile]) -> list[CappedRuleSetProfile]:
        matched: list[CappedRuleSetProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_rule_set_profiles(
    store: CappedRuleSetProfileStore,
    query: CappedRuleSetProfileQuery,
) -> list[CappedRuleSetProfile]:
    return query.apply(store.list())


@dataclass
class CappedRuleSetProfileView:
    """How screens and exports show a capped rule set profile."""

    code_text: str
    title: str
    currency: str
    margin_text: str
    locale_text: str
    accuracy_text: str
    checksum: str
    visible: str
    status_label: str


def to_capped_rule_set_profile_view(item: CappedRuleSetProfile) -> CappedRuleSetProfileView:
    return CappedRuleSetProfileView(
        code_text=item.code,
        title=truncate(item.title, 80),
        currency=item.currency,
        margin_text=format(item.margin, ".2f"),
        locale_text=truncate(item.locale, 64),
        accuracy_text=format(item.accuracy, ".2f"),
        checksum=item.checksum,
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_capped_rule_set_profile_views(items: list[CappedRuleSetProfile]) -> list[CappedRuleSetProfileView]:
    views: list[CappedRuleSetProfileView] = []
    for item in items:
        views.append(to_capped_rule_set_profile_view(item))
    return views


def sum_capped_rule_set_profile_view(view: CappedRuleSetProfileView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_accuracy = float(view.accuracy_text)
    return parsed_margin + parsed_accuracy


@dataclass
class CappedRuleSetProfileReport:
    """Totals of capped rule set profiles by locale."""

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


def build_capped_rule_set_profile_report(
    title: str,
    items: list[CappedRuleSetProfile],
    clock: Clock,
) -> CappedRuleSetProfileReport:
    groups: dict[str, list[CappedRuleSetProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedRuleSetProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return CappedRuleSetProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedRuleSetProfileWorkflow:
    """Moves capped rule set profiles through their life cycle and keeps a journal of what it did."""

    store: CappedRuleSetProfileStore
    validator: CappedRuleSetProfileValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped rule set profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedRuleSetProfileStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped rule set profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedRuleSetProfileStatus.WITHDRAWN)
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


def new_capped_rule_set_profile_workflow(
    store: CappedRuleSetProfileStore,
    clock: Clock,
) -> CappedRuleSetProfileWorkflow:
    return CappedRuleSetProfileWorkflow(
        store=store,
        validator=default_capped_rule_set_profile_validator(),
        clock=clock,
        journal=[],
    )


def probe_capped_rule_set_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-rule-set-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_capped_rule_set_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_rule_set_profile_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
