"""Profile agreements: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ProfileAgreementStatus(StrEnum):
    """Where a profile agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ProfileAgreement:
    """The record of a profile agreement and its current status."""

    code: str
    label: str
    locale: str
    country: str
    dataset_id: str
    amount: float
    archived: bool
    sample_rate: float
    status: ProfileAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ProfileAgreementStatus) -> bool:
        match self.status:
            case ProfileAgreementStatus.OPEN:
                return next_ == ProfileAgreementStatus.RESOLVED
            case ProfileAgreementStatus.IN_REVIEW:
                return next_ == ProfileAgreementStatus.RESOLVED
            case ProfileAgreementStatus.RESOLVED:
                match next_:
                    case ProfileAgreementStatus.REOPENED:
                        return True
                return False
            case ProfileAgreementStatus.REOPENED:
                return next_ == ProfileAgreementStatus.ARCHIVED
        return False

    def move_to(self, next_: ProfileAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_total(self) -> float:
        return round(self.amount * self.sample_rate, 2)

    def copy(self) -> ProfileAgreement:
        return ProfileAgreement(
            code=self.code,
            label=self.label,
            locale=self.locale,
            country=self.country,
            dataset_id=self.dataset_id,
            amount=self.amount,
            archived=self.archived,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_profile_agreement(code: str, label: str) -> ProfileAgreement:
    """Starts a profile agreement in status open."""
    return ProfileAgreement(
        code=code,
        label=label,
        locale="",
        country="",
        dataset_id="",
        amount=0.0,
        archived=False,
        sample_rate=0.0,
        status=ProfileAgreementStatus.OPEN,
    )


class ProfileAgreementRule(Protocol):
    """A rule a profile agreement must pass. Check returns its problems, or none."""

    def check(self, item: ProfileAgreement) -> list[str]: ...


@dataclass
class ProfileAgreementCodePrefixRule:
    prefix: str

    def check(self, item: ProfileAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ProfileAgreementRequiredLocaleRule:
    message: str

    def check(self, item: ProfileAgreement) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileAgreementLocaleLengthRule:
    max_length: int

    def check(self, item: ProfileAgreement) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileAgreementArchivedGuardRule:
    limit: float

    def check(self, item: ProfileAgreement) -> list[str]:
        if item.archived and item.amount > self.limit:
            return [f"amount {item.amount} exceeds {self.limit} while archived"]
        return []


@dataclass
class ProfileAgreementLabelLengthRule:
    max_length: int

    def check(self, item: ProfileAgreement) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileAgreementValidator:
    """Runs every rule of a profile agreement."""

    rules: list[ProfileAgreementRule]

    def validate(self, item: ProfileAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ProfileAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_agreement_validator() -> ProfileAgreementValidator:
    return ProfileAgreementValidator(
        rules=[ProfileAgreementCodePrefixRule(prefix="ACM"), ProfileAgreementRequiredLocaleRule(message="profile agreement needs an entry"), ProfileAgreementLocaleLengthRule(max_length=16), ProfileAgreementArchivedGuardRule(limit=1.1), ProfileAgreementLabelLengthRule(max_length=32)],
    )


class ProfileAgreementStore(Protocol):
    """Keeps profile agreements by code."""

    def find(self, code: str) -> ProfileAgreement | None: ...

    def save(self, item: ProfileAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileAgreement]: ...


@dataclass
class MemoryProfileAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileAgreement]
    order: list[str]

    def find(self, code: str) -> ProfileAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileAgreement) -> None:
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

    def list(self) -> list[ProfileAgreement]:
        out: list[ProfileAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_agreement_store() -> ProfileAgreementStore:
    return MemoryProfileAgreementStore(items={}, order=[])


@dataclass
class CachedProfileAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileAgreementStore
    entries: dict[str, ProfileAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileAgreement]:
        return self.inner.list()


def new_cached_profile_agreement_store(
    inner: MemoryProfileAgreementStore,
    ttl: int,
    clock: Clock,
) -> ProfileAgreementStore:
    return CachedProfileAgreementStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileAgreementQuery:
    """Selects profile agreements. Empty fields match all."""

    locale: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileAgreement) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileAgreement]) -> list[ProfileAgreement]:
        matched: list[ProfileAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_agreements(store: ProfileAgreementStore, query: ProfileAgreementQuery) -> list[ProfileAgreement]:
    return query.apply(store.list())


@dataclass
class ProfileAgreementView:
    """How screens and exports show a profile agreement."""

    code: str
    label: str
    locale_text: str
    country: str
    dataset_id_text: str
    amount: str
    archived_text: str
    sample_rate_text: str
    status_label: str


def to_profile_agreement_view(item: ProfileAgreement) -> ProfileAgreementView:
    return ProfileAgreementView(
        code=truncate(item.code, 40),
        label=item.label,
        locale_text=truncate(item.locale, 40),
        country=item.country,
        dataset_id_text=item.dataset_id,
        amount=format(item.amount, ".2f"),
        archived_text=f"{item.archived}",
        sample_rate_text=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_profile_agreement_views(items: list[ProfileAgreement]) -> list[ProfileAgreementView]:
    views: list[ProfileAgreementView] = []
    for item in items:
        views.append(to_profile_agreement_view(item))
    return views


def sum_profile_agreement_view(view: ProfileAgreementView) -> float:
    parsed_amount = float(view.amount)
    parsed_sample_rate = float(view.sample_rate_text)
    return parsed_amount + parsed_sample_rate


@dataclass
class ProfileAgreementReport:
    """Totals of profile agreements by locale."""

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


def build_profile_agreement_report(
    title: str,
    items: list[ProfileAgreement],
    clock: Clock,
) -> ProfileAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return ProfileAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ProfileAgreementWorkflow:
    """Moves profile agreements through their life cycle and keeps a journal of what it did."""

    store: ProfileAgreementStore
    validator: ProfileAgreementValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfileAgreementStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfileAgreementStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_profile_agreement_workflow(store: ProfileAgreementStore, clock: Clock) -> ProfileAgreementWorkflow:
    return ProfileAgreementWorkflow(
        store=store,
        validator=default_profile_agreement_validator(),
        clock=clock,
        journal=[],
    )


def profile_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_profile_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def profile_agreement_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_profile_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
