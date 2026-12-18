"""Validation outcomes and local repair audit records."""

from typing import Literal

from pydantic import Field

from schemas.common import DataModel, Identifier, VerificationStatus


class ValidationIssue(DataModel):
    issue_id: Identifier
    error_type: Identifier
    severity: Literal["error", "warning", "info"]
    target_ref: Identifier
    field_path: str = ""
    message: Identifier
    evidence_refs: list[str] = Field(default_factory=list)
    suggested_repair: str | None = None
    retryable: bool = False
    status: Literal["open", "resolved", "unverified"] = "open"


class ValidationCheck(DataModel):
    name: Identifier
    status: Literal["passed", "failed", "unverified", "not_applicable"]
    details: str


class ValidationReport(DataModel):
    status: Literal["passed", "failed", "partial"]
    checks: list[ValidationCheck]
    issues: list[ValidationIssue]
    shapes_targeted: int = 0
    positive_instances: int = 0
    negative_instances: int = 0


class RepairPatch(DataModel):
    target_kind: Literal["concept", "constraint", "axiom", "rule"]
    target_ref: Identifier
    review_status: VerificationStatus
    reason: Identifier


class RepairRecord(DataModel):
    target_ref: Identifier
    before: VerificationStatus
    after: VerificationStatus
    reason: Identifier


class ReferenceRepair(DataModel):
    field_path: Identifier
    before: Identifier
    after: Identifier
