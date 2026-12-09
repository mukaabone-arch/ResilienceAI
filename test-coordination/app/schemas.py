"""Request models. Responses are plain JSON records from the service layer."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

Crit = Literal["Critical", "High", "Medium", "Low"]
Cat = Literal["Infrastructure", "Application", "Database", "Cyber", "Business"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProgrammeIn(Model):
    name: str = Field(max_length=200)
    programme_code: str = Field(max_length=50)
    financial_year: str = Field(max_length=20)
    start_date: date
    end_date: date
    owner_user_id: Optional[UUID] = None


class TemplateIn(Model):
    template_key: str = Field(max_length=80)
    name: str = Field(max_length=200)
    category: Cat
    description: Optional[str] = None
    default_duration: int = Field(gt=0)
    definition: dict[str, Any] = Field(default_factory=dict, description=(
        "{activities:[{code,title,category,priority,due_offset_hours,is_mandatory,evidence_required}],"
        " dependencies:[[pred_code,succ_code,mandatory?]], readiness_items:[{title,is_mandatory,evidence_required,activity_code}],"
        " milestones:[{title,offset_minutes}]}"))


class EventIn(Model):
    programme_id: UUID
    template_id: Optional[UUID] = None
    title: str = Field(max_length=250)
    description: Optional[str] = None
    objectives: Optional[str] = None
    business_impact: Optional[str] = None
    category: Cat
    criticality: Crit
    planned_start_at: AwareDatetime
    planned_end_at: AwareDatetime
    timezone: str = "UTC"
    owner_user_id: Optional[UUID] = None
    test_manager_user_id: Optional[UUID] = None
    business_service_ids: list[UUID] = Field(default_factory=list)
    blackout_override_reason: Optional[str] = None
    rto_target_minutes: Optional[int] = Field(default=None, gt=0, le=100000)
    rpo_target_minutes: Optional[int] = Field(default=None, ge=0, le=100000)


class EventPatch(Model):
    expected_version: int
    title: Optional[str] = Field(default=None, max_length=250)
    description: Optional[str] = None
    objectives: Optional[str] = None
    business_impact: Optional[str] = None
    criticality: Optional[Crit] = None
    test_manager_user_id: Optional[UUID] = None
    manager_change_reason: Optional[str] = Field(default=None, max_length=500)
    planned_start_at: Optional[AwareDatetime] = None
    planned_end_at: Optional[AwareDatetime] = None
    timezone: Optional[str] = None
    reschedule_reason: Optional[str] = None
    blackout_override_reason: Optional[str] = None
    rto_target_minutes: Optional[int] = Field(default=None, gt=0, le=100000)
    rpo_target_minutes: Optional[int] = Field(default=None, ge=0, le=100000)


class TransitionIn(Model):
    action: str
    reason: Optional[str] = None
    expected_version: Optional[int] = None


class OutcomeIn(Model):
    outcome: Literal["Successful", "Partial", "Failed", "Aborted"]
    summary: Optional[str] = None
    expected_version: Optional[int] = None


class ScopeIn(Model):
    business_service_id: Optional[UUID] = None
    name: Optional[str] = None
    item_type: str = "BusinessService"


class StakeholderIn(Model):
    user_id: Optional[UUID] = None
    team_id: Optional[UUID] = None
    event_role: str = Field(max_length=60)
    responsibility: Optional[str] = None
    is_primary: bool = True
    alternate_user_id: Optional[UUID] = None


class LegalHoldIn(Model):
    on: bool
    reason: Optional[str] = Field(default=None, max_length=1000)


class RespondIn(Model):
    accept: bool
    comment: Optional[str] = None


class ReplaceIn(Model):
    new_user_id: UUID
    reason: str


class ActivityIn(Model):
    activity_code: str = Field(max_length=60)
    title: str = Field(max_length=250)
    description: Optional[str] = None
    category: Optional[str] = None
    priority: Crit = "Medium"
    stakeholder_id: Optional[UUID] = None
    planned_start_at: Optional[AwareDatetime] = None
    due_at: Optional[AwareDatetime] = None
    is_mandatory: bool = True
    evidence_required: bool = False
    review_required: bool = False
    reviewer_user_id: Optional[UUID] = None
    depends_on: list[UUID] = Field(default_factory=list, max_length=50)


class PredecessorsIn(Model):
    depends_on: list[UUID] = Field(max_length=50)


class ActivityPatch(Model):
    expected_version: Optional[int] = None
    status: Optional[Literal["Not Started", "In Progress", "Blocked", "Submitted"]] = None
    blocked_reason: Optional[str] = None
    comment: Optional[str] = None
    stakeholder_id: Optional[UUID] = None
    due_at: Optional[AwareDatetime] = None


class ReviewIn(Model):
    accept: bool
    comment: Optional[str] = None


class DependencyIn(Model):
    predecessor_activity_id: UUID
    successor_activity_id: UUID
    dependency_type: Literal["finish-to-start"] = "finish-to-start"
    is_mandatory: bool = True


class ReadinessItemIn(Model):
    title: str = Field(max_length=250)
    description: Optional[str] = None
    owner_user_id: Optional[UUID] = None
    owning_team_id: Optional[UUID] = None
    category: Optional[str] = Field(default=None, max_length=100)
    reference: Optional[str] = Field(default=None, max_length=60)
    activity_id: Optional[UUID] = None
    is_mandatory: bool = True
    evidence_required: bool = False


class ReadinessPatch(Model):
    status: Literal["Pending", "In Progress", "Ready", "Blocked", "Failed"]
    comment: Optional[str] = None
    owner_user_id: Optional[UUID] = None
    expected_version: Optional[int] = None


class ReadinessUpdateIn(Model):
    """POST /test-events/{id}/readiness (Appendix A): batch update of items."""
    updates: list[dict[str, Any]]


class EvidenceIn(Model):
    evidence_type: Literal["Report", "Screenshot", "Log", "Approval", "ExternalRecord", "Other"]
    storage_reference: str = Field(max_length=500)
    filename: Optional[str] = Field(default=None, max_length=255)
    checksum: Optional[str] = None
    supersedes_id: Optional[UUID] = None


class IssueIn(Model):
    title: str = Field(max_length=250)
    description: Optional[str] = None
    severity: Crit
    issue_type: Literal["Blocker", "Finding", "Risk", "Incident"]
    activity_id: Optional[UUID] = None
    root_cause: Optional[str] = None
    owner_user_id: Optional[UUID] = None
    due_at: Optional[AwareDatetime] = None


class IssuePatch(Model):
    status: Optional[Literal["Open", "In Progress", "Resolved", "Closed"]] = None
    comment: Optional[str] = None
    owner_user_id: Optional[UUID] = None
    due_at: Optional[AwareDatetime] = None
    root_cause: Optional[str] = None
    severity: Optional[Crit] = None


class RemediationIn(Model):
    title: str = Field(max_length=250)
    owner_user_id: UUID
    due_at: AwareDatetime


class RemediationPatch(Model):
    status: Literal["Open", "In Progress", "Submitted", "Accepted"]
    resolution_evidence_id: Optional[UUID] = None


class MeasurementIn(Model):
    measurement_type: Literal["RTO", "RPO", "Availability", "Other"]
    target_value: Decimal
    target_unit: Literal["Seconds", "Minutes", "Hours", "Percentage"]
    actual_value: Decimal
    unit: Literal["Seconds", "Minutes", "Hours", "Percentage"]
    evidence_id: Optional[UUID] = None


class DissentIn(Model):
    user_id: UUID
    kind: Literal["Dissent", "Concern"] = "Dissent"
    reason: str = Field(min_length=1, max_length=2000)


class ApprovalIn(Model):
    approval_type: Literal["Go/No-go", "ReadinessException", "Resume", "Business", "RiskReview", "Closure"]
    decision: Literal["Approved", "Rejected", "Conditional"]
    comments: Optional[str] = None
    conditions: Optional[str] = None
    subject_id: Optional[UUID] = None
    # Go/no-go only: who took part in the decision, and any disagreement raised in the call (sealed with the record).
    present_user_ids: list[UUID] = Field(default_factory=list, max_length=200)
    dissents: list[DissentIn] = Field(default_factory=list, max_length=50)


class LaterDissentIn(Model):
    kind: Literal["Dissent", "Concern"] = "Dissent"
    reason: str = Field(min_length=1, max_length=2000)


class ApprovalRequestIn(Model):
    approval_type: str
    approver_user_ids: list[UUID]


class AnnouncementIn(Model):
    message: str = Field(min_length=1, max_length=4000)


class LogIn(Model):
    log_type: Literal["Status", "Decision", "Milestone"]
    message: str = Field(min_length=1, max_length=4000)
    activity_id: Optional[UUID] = None
    occurred_at: Optional[AwareDatetime] = None
    external_reference: Optional[str] = None


class MilestonePatch(Model):
    status: Literal["Pending", "Completed", "Delayed"]
    actual_at: Optional[AwareDatetime] = None


class CloseIn(Model):
    expected_version: Optional[int] = None




class BlackoutIn(Model):
    name: str = Field(max_length=200)
    starts_at: AwareDatetime
    ends_at: AwareDatetime


class SeriesIn(EventIn):
    frequency: Literal["weekly", "monthly", "quarterly", "half_yearly", "yearly"]
    count: int = Field(ge=2, le=52)
    skip_blackout_occurrences: bool = False


class AiGenerateIn(Model):
    feature: Literal["blocker_briefing", "slip_forecast", "status_summary", "message_draft"]
    kind: Optional[Literal["reminder", "escalation", "readiness_update", "go_request"]] = None


class AiDecisionIn(Model):
    action: Literal["accept", "dismiss"]
    feedback: Optional[str] = Field(default=None, max_length=1000)
    subject: Optional[str] = Field(default=None, max_length=250)
    intro: Optional[str] = Field(default=None, max_length=4000)
    exclude_recipients: list[UUID] = Field(default_factory=list)


class PrecheckFeedbackIn(Model):
    key: str = Field(max_length=40)
    verdict: Literal["wrong", "right"]
    note: Optional[str] = Field(default=None, max_length=1000)


class LessonApplyIn(Model):
    title: Optional[str] = Field(default=None, max_length=250)
    owner_user_id: Optional[UUID] = None
    is_mandatory: bool = True
    evidence_required: bool = False


class LessonDismissIn(Model):
    reason: str = Field(min_length=1, max_length=2000)


class RunbookLinkIn(Model):
    integration_id: UUID
    job_template_id: int = Field(gt=0)
    extra_vars: dict[str, Any] = Field(default_factory=dict)
    timeout_minutes: int = Field(default=120, ge=1, le=1440)
    launch_mode: Literal["approve", "auto"] = "approve"


class ActivityUpdateIn(Model):
    message: str = Field(min_length=1, max_length=1500)


class RunRequestIn(Model):
    reason: str = Field(min_length=1, max_length=2000)


class RunDecisionIn(Model):
    approve: bool
    note: Optional[str] = Field(default=None, max_length=2000)


class SuspendIn(Model):
    reason: str = Field(min_length=1, max_length=1000)


class PolicyDraftIn(Model):
    rules: list[dict[str, Any]]
    rationale: str = Field(default="", max_length=5000)
    review_by: date


class PolicyDecisionIn(Model):
    approve: bool
    note: str = Field(min_length=1, max_length=2000)


class RevokeIn(Model):
    reason: str = Field(min_length=1, max_length=2000)


class ExecutionSetupIn(Model):
    mode: str = Field(pattern="^(Manual|Assisted|Automated)$")
    reason: Optional[str] = Field(default=None, max_length=2000)


class ExecutionChangeIn(Model):
    mode: str = Field(pattern="^(Manual|Assisted|Automated)$")
    reason: str = Field(min_length=1, max_length=2000)
    apply_to_live: bool = False


class ExecutionDecisionIn(Model):
    approve: bool
    note: str = Field(min_length=1, max_length=2000)


class ScopedModeIn(Model):
    mode: Optional[str] = Field(default=None, pattern="^(Manual|Assisted)$")
    reason: str = Field(min_length=1, max_length=2000)
    apply_to_live: bool = False


class ReadinessOwnerIn(Model):
    owner_user_id: Optional[UUID] = None
    owning_team_id: Optional[UUID] = None
    set_team: bool = False            # true: owning_team_id (possibly null) replaces the team
    reason: Optional[str] = Field(default=None, max_length=1000)


class CoveragePolicyItem(Model):
    criticality: Literal["Critical", "High", "Medium", "Low"]
    frequency_months: Optional[int] = Field(default=None, ge=1, le=60)
    due_soon_days: Optional[int] = Field(default=None, ge=7, le=180)


class CoveragePolicyIn(Model):
    items: list[CoveragePolicyItem]


class ContactIn(Model):
    phone: Optional[str] = Field(default=None, max_length=40)


class HelpAskIn(Model):
    question: str = Field(max_length=2000)
    page: Optional[str] = Field(default=None, max_length=500)


class HelpFeedbackIn(Model):
    helpful: bool


class ApplicationIn(Model):
    code: str = Field(min_length=1, max_length=60)
    name: str = Field(min_length=1, max_length=200)
    criticality: Crit = "Medium"
    test_manager_user_id: Optional[UUID] = None
    business_owner_user_id: Optional[UUID] = None
    technical_lead_user_id: Optional[UUID] = None


class ApplicationPatch(Model):
    name: Optional[str] = Field(default=None, max_length=200)
    criticality: Optional[Crit] = None
    test_manager_user_id: Optional[UUID] = None
    business_owner_user_id: Optional[UUID] = None
    technical_lead_user_id: Optional[UUID] = None


class HandoverItem(Model):
    kind: str = Field(max_length=60)
    id: UUID
    to: UUID


class HandoverIn(Model):
    reason: str = Field(min_length=1, max_length=500)
    assignments: list[HandoverItem] = Field(min_length=1, max_length=5000)


class LeftIn(Model):
    reason: str = Field(min_length=1, max_length=500)
    left_on: Optional[AwareDatetime] = None


class ReasonIn(Model):
    reason: str = Field(min_length=1, max_length=500)
