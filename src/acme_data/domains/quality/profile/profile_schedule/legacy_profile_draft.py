"""Legacy profile drafts: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.run_manifest.check_run_slot import check_run_slot_weight
from acme_data.domains.quality.check_run.run_manifest.global_check_run_manifest import GlobalCheckRunManifest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyProfileDraftStatus(StrEnum):
    """Where a legacy profile draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyProfileDraft:
    """A legacy profile draft. Its code is unique within a tenant."""

    code: str
    label: str
    currency: str
    ratio: float
    null_ratio: float
    threshold: float
    phone: str
    status: LegacyProfileDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyProfileDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyProfileDraftStatus) -> bool:
        match self.status:
            case LegacyProfileDraftStatus.OPEN:
                match next_:
                    case LegacyProfileDraftStatus.ARCHIVED:
                        return True
                return False
            case LegacyProfileDraftStatus.IN_REVIEW:
                match next_:
                    case LegacyProfileDraftStatus.REOPENED | LegacyProfileDraftStatus.ARCHIVED:
                        return True
                return False
            case LegacyProfileDraftStatus.RESOLVED:
                return next_ == LegacyProfileDraftStatus.ARCHIVED
            case LegacyProfileDraftStatus.REOPENED:
                return next_ == LegacyProfileDraftStatus.ARCHIVED
        return False

    def move_to(self, next_: LegacyProfileDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy profile draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy profile draft'} {self.code}"

    def net_load(self) -> float:
        return round(self.null_ratio * self.ratio, 2)

    def copy(self) -> LegacyProfileDraft:
        return LegacyProfileDraft(
            code=self.code,
            label=self.label,
            currency=self.currency,
            ratio=self.ratio,
            null_ratio=self.null_ratio,
            threshold=self.threshold,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_profile_draft(code: str, label: str) -> LegacyProfileDraft:
    """Starts a legacy profile draft in status open."""
    return LegacyProfileDraft(
        code=code,
        label=label,
        currency="",
        ratio=0.0,
        null_ratio=0.0,
        threshold=0.0,
        phone="",
        status=LegacyProfileDraftStatus.OPEN,
    )


class LegacyProfileDraftRule(Protocol):
    """A rule a legacy profile draft must pass. Check returns its problems, or none."""

    def check(self, item: LegacyProfileDraft) -> list[str]: ...


@dataclass
class LegacyProfileDraftRequiredPhoneRule:
    message: str

    def check(self, item: LegacyProfileDraft) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyProfileDraftLabelLengthRule:
    max_length: int

    def check(self, item: LegacyProfileDraft) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyProfileDraftAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: LegacyProfileDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is duplicated"]
        return []


@dataclass
class LegacyProfileDraftPhoneLengthRule:
    max_length: int

    def check(self, item: LegacyProfileDraft) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyProfileDraftValidator:
    """Runs every rule of a legacy profile draft."""

    rules: list[LegacyProfileDraftRule]

    def validate(self, item: LegacyProfileDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyProfileDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyProfileDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_profile_draft_validator() -> LegacyProfileDraftValidator:
    return LegacyProfileDraftValidator(
        rules=[LegacyProfileDraftRequiredPhoneRule(message="legacy profile draft needs an entry"), LegacyProfileDraftLabelLengthRule(max_length=1000), LegacyProfileDraftAllowedCurrencyRule(allowed=[]), LegacyProfileDraftPhoneLengthRule(max_length=64)],
    )


class LegacyProfileDraftStore(Protocol):
    """Keeps legacy profile drafts by code."""

    def find(self, code: str) -> LegacyProfileDraft | None: ...

    def save(self, item: LegacyProfileDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyProfileDraft]: ...


@dataclass
class MemoryLegacyProfileDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyProfileDraft]
    order: list[str]

    def find(self, code: str) -> LegacyProfileDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyProfileDraft) -> None:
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

    def list(self) -> list[LegacyProfileDraft]:
        out: list[LegacyProfileDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_profile_draft_store() -> LegacyProfileDraftStore:
    return MemoryLegacyProfileDraftStore(items={}, order=[])


@dataclass
class CachedLegacyProfileDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyProfileDraftStore
    entries: dict[str, LegacyProfileDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyProfileDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyProfileDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyProfileDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyProfileDraft]:
        return self.inner.list()


def new_cached_legacy_profile_draft_store(
    inner: MemoryLegacyProfileDraftStore,
    ttl: int,
    clock: Clock,
) -> LegacyProfileDraftStore:
    return CachedLegacyProfileDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyProfileDraftQuery:
    """Selects legacy profile drafts. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyProfileDraft) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyProfileDraft]) -> list[LegacyProfileDraft]:
        matched: list[LegacyProfileDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_profile_drafts(
    store: LegacyProfileDraftStore,
    query: LegacyProfileDraftQuery,
) -> list[LegacyProfileDraft]:
    return query.apply(store.list())


class LegacyProfileDraftFactor(Protocol):
    """One step of the legacy profile draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyProfileDraft, value: float) -> float: ...


@dataclass
class TieredLegacyProfileDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyProfileDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLegacyProfileDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyProfileDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedLegacyProfileDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyProfileDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyProfileDraftRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: LegacyProfileDraft, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class LegacyProfileDraftEngine:
    """Runs the legacy profile draft steps in order and keeps a trace of each."""

    steps: list[LegacyProfileDraftFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyProfileDraft) -> float:
        current = item.net_load()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyProfileDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_profile_draft_engine(flags: Registry) -> LegacyProfileDraftEngine:
    return LegacyProfileDraftEngine(
        steps=[TieredLegacyProfileDraftAdjuster(bounds=[1065.0, 6819.0, 9056.0], rates=[0.95, 1.07, 1.07]), CapLegacyProfileDraftAdjuster(cap=40048.0), FlaggedLegacyProfileDraftAdjuster(flags=flags, flag="legacy-profile-draft-rolling", percent=2.8), LegacyProfileDraftRatioOffsetAdjuster(weight=0.34)],
        trace=[],
        floor=1.1,
        ceiling=1006.5,
    )


@dataclass
class LegacyProfileDraftReport:
    """Totals of legacy profile drafts by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_legacy_profile_draft_report(
    title: str,
    items: list[LegacyProfileDraft],
    clock: Clock,
) -> LegacyProfileDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return LegacyProfileDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyProfileDraftService:
    """Moves legacy profile drafts through their life cycle and keeps a journal of what it did."""

    store: LegacyProfileDraftStore
    validator: LegacyProfileDraftValidator
    clock: Clock
    journal: list[str]
    engine: LegacyProfileDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy profile draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyProfileDraftStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy profile draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyProfileDraftStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy profile draft {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_legacy_profile_draft_service(
    store: LegacyProfileDraftStore,
    clock: Clock,
    flags: Registry,
) -> LegacyProfileDraftService:
    return LegacyProfileDraftService(
        store=store,
        validator=default_legacy_profile_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_profile_draft_engine(flags),
    )


def legacy_profile_draft_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_legacy_profile_draft(score: float) -> str:
    """Names the band a legacy profile draft score falls in."""
    if score < 1.7:
        return "medium"
    if score < 59.8:
        return "elevated"
    return "watch"


def merge_legacy_profile_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_profile_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def summarize_global_check_run_manifests_for_draft(items: list[GlobalCheckRunManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_legacy_profile_drafts_from_manifest(items: list[GlobalCheckRunManifest]) -> list[LegacyProfileDraft]:
    out: list[LegacyProfileDraft] = []
    for item in items:
        derived = new_legacy_profile_draft(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def apply_legacy_profile_draft(item: LegacyProfileDraft) -> float:
    return check_run_slot_weight(1, True)
