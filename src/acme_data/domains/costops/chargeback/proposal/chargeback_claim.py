"""Chargeback claims: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.slot.chargeback_draft import ChargebackDraft
from acme_data.domains.costops.chargeback.slot.manual_chargeback_rollup import classify_manual_chargeback_rollup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ChargebackClaimStatus(StrEnum):
    """Where a chargeback claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ChargebackClaim:
    """A chargeback claim. Its code is unique within a tenant."""

    code: str
    title: str
    margin: float
    floor_value: float
    revision: int
    summary: str
    status: ChargebackClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ChargebackClaimStatus) -> bool:
        match self.status:
            case ChargebackClaimStatus.OPEN:
                match next_:
                    case ChargebackClaimStatus.IN_REVIEW | ChargebackClaimStatus.REOPENED:
                        return True
                return False
            case ChargebackClaimStatus.IN_REVIEW:
                match next_:
                    case ChargebackClaimStatus.REOPENED:
                        return True
                return False
            case ChargebackClaimStatus.RESOLVED:
                return next_ == ChargebackClaimStatus.REOPENED or next_ == ChargebackClaimStatus.ARCHIVED
            case ChargebackClaimStatus.REOPENED:
                match next_:
                    case ChargebackClaimStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ChargebackClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'chargeback claim'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.revision) + self.margin, 2)

    def copy(self) -> ChargebackClaim:
        return ChargebackClaim(
            code=self.code,
            title=self.title,
            margin=self.margin,
            floor_value=self.floor_value,
            revision=self.revision,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_chargeback_claim(code: str, title: str) -> ChargebackClaim:
    """Starts a chargeback claim in status open."""
    return ChargebackClaim(
        code=code,
        title=title,
        margin=0.0,
        floor_value=0.0,
        revision=0,
        summary="",
        status=ChargebackClaimStatus.OPEN,
    )


class ChargebackClaimRule(Protocol):
    """A rule a chargeback claim must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackClaim) -> list[str]: ...


@dataclass
class ChargebackClaimMarginRangeRule:
    min: float
    max: float

    def check(self, item: ChargebackClaim) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class ChargebackClaimCodeLengthRule:
    max_length: int

    def check(self, item: ChargebackClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackClaimFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: ChargebackClaim) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ChargebackClaimRequiredCodeRule:
    message: str

    def check(self, item: ChargebackClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackClaimValidator:
    """Runs every rule of a chargeback claim."""

    rules: list[ChargebackClaimRule]

    def validate(self, item: ChargebackClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_claim_validator() -> ChargebackClaimValidator:
    return ChargebackClaimValidator(
        rules=[ChargebackClaimMarginRangeRule(min=2.8, max=4817.6), ChargebackClaimCodeLengthRule(max_length=64), ChargebackClaimFloorValueRangeRule(min=3.5, max=4630.0), ChargebackClaimRequiredCodeRule(message="chargeback claim needs this field")],
    )


class ChargebackClaimStore(Protocol):
    """Keeps chargeback claims by code."""

    def find(self, code: str) -> ChargebackClaim | None: ...

    def save(self, item: ChargebackClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackClaim]: ...


@dataclass
class MemoryChargebackClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackClaim]
    order: list[str]

    def find(self, code: str) -> ChargebackClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackClaim) -> None:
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

    def list(self) -> list[ChargebackClaim]:
        out: list[ChargebackClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_claim_store() -> ChargebackClaimStore:
    return MemoryChargebackClaimStore(items={}, order=[])


@dataclass
class CachedChargebackClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackClaimStore
    entries: dict[str, ChargebackClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackClaim]:
        return self.inner.list()


def new_cached_chargeback_claim_store(
    inner: MemoryChargebackClaimStore,
    ttl: int,
    clock: Clock,
) -> ChargebackClaimStore:
    return CachedChargebackClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ChargebackClaimQuery:
    """Selects chargeback claims. Empty fields match all."""

    title: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackClaim) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackClaim]) -> list[ChargebackClaim]:
        matched: list[ChargebackClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_claims(store: ChargebackClaimStore, query: ChargebackClaimQuery) -> list[ChargebackClaim]:
    return query.apply(store.list())


class ChargebackClaimStep(Protocol):
    """One step of the chargeback claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackClaim, value: float) -> float: ...


@dataclass
class RoundingChargebackClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ChargebackClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentChargebackClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ChargebackClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredChargebackClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ChargebackClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChargebackClaimEngine:
    """Runs the chargeback claim steps in order and keeps a trace of each."""

    steps: list[ChargebackClaimStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ChargebackClaim) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[ChargebackClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_chargeback_claim_engine() -> ChargebackClaimEngine:
    return ChargebackClaimEngine(
        steps=[RoundingChargebackClaimAdjuster(step=5.0), PercentChargebackClaimAdjuster(percent=9.7), TieredChargebackClaimAdjuster(bounds=[3145.0, 6880.0], rates=[0.95, 1.14])],
        trace=[],
        floor=0.5,
        ceiling=61061.4,
    )


@dataclass
class ChargebackClaimView:
    """How screens and exports show a chargeback claim."""

    code: str
    title: str
    margin_text: str
    floor_value: str
    revision: str
    summary: str
    status_label: str


def to_chargeback_claim_view(item: ChargebackClaim) -> ChargebackClaimView:
    return ChargebackClaimView(
        code=item.code,
        title=item.title,
        margin_text=format(item.margin, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        revision=str(item.revision),
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_claim_views(items: list[ChargebackClaim]) -> list[ChargebackClaimView]:
    views: list[ChargebackClaimView] = []
    for item in items:
        views.append(to_chargeback_claim_view(item))
    return views


def sum_chargeback_claim_view(view: ChargebackClaimView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_floor_value = float(view.floor_value)
    parsed_revision = int(view.revision)
    return parsed_margin + parsed_floor_value + float(parsed_revision)


@dataclass
class ChargebackClaimService:
    """Moves chargeback claims through their life cycle and keeps a journal of what it did."""

    store: ChargebackClaimStore
    validator: ChargebackClaimValidator
    clock: Clock
    journal: list[str]
    engine: ChargebackClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(ChargebackClaimStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ChargebackClaimStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback claim {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_chargeback_claim_service(store: ChargebackClaimStore, clock: Clock) -> ChargebackClaimService:
    return ChargebackClaimService(
        store=store,
        validator=default_chargeback_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_chargeback_claim_engine(),
    )


def merge_chargeback_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def chargeback_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_chargeback_claim(score: float) -> str:
    """Names the band a chargeback claim score falls in."""
    if score < 24.1:
        return "critical"
    if score < 63.3:
        return "high"
    if score < 66.9:
        return "ok"
    if score < 85.3:
        return "elevated"
    return "minimal"


def chargeback_claim_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_chargeback_drafts_for_claim(items: list[ChargebackDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_chargeback_claims_from_draft(items: list[ChargebackDraft]) -> list[ChargebackClaim]:
    out: list[ChargebackClaim] = []
    for item in items:
        derived = new_chargeback_claim(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def resolve_chargeback_claim(item: ChargebackClaim) -> str:
    return classify_manual_chargeback_rollup(item.weighted_exposure())
