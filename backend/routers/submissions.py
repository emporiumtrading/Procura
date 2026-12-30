"""
Submissions Router
CRUD operations for proposal submissions and workflow management.

Gap fixes applied:
- Sequential task unlock (tasks 3-5 unlock when prerequisites complete)
- Sequential approval enforcement (legal must be approved before finance)
- Independent file scanning before private storage
- Opportunity update propagation (sync deadline/status changes)
"""
from fastapi import Response
from ..database import get_supabase_client
from ..security.audit import sign_audit_log
from ..security.uploads import store_private
from ..automation.submission_engine import build_package, receipt_event, verified_attachment
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File, status
from supabase import Client
import structlog

from pydantic import BaseModel

from ..dependencies import get_current_user, require_officer, get_request_supabase
from ..models import (
    SubmissionResponse,
    SubmissionListResponse,
    SubmissionCreate,
    SubmissionUpdate,
    SubmissionStatus,
    ApprovalStatus,
    BaseResponse,
    SubmissionExecuteRequest,
    SubmissionExecuteResponse
)

logger = structlog.get_logger()

router = APIRouter()

# Allowed upload MIME types (basic safety check)
ALLOWED_MIME_TYPES = {
    "application/pdf",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "text/plain",
    "text/csv",
    "image/png",
    "image/jpeg",
    "image/gif",
    "application/zip",
}

MAX_FILE_SIZE = 50 * 1024 * 1024  # 50 MB


# ===========================================
# Helper: Auto-unlock dependent tasks
# ===========================================

async def _unlock_dependent_tasks(submission_id: str, supabase: Client):
    """
    Unlock tasks 3-5 when their prerequisites are met.
    Task ordering: Checklist(1) + Upload(2) → Legal(3) → Finance(4) → Final(5)
    """
    tasks = (
        supabase.table("submission_tasks")
        .select("id, title, completed, locked")
        .eq("submission_id", submission_id)
        .order("created_at")
        .execute()
    )
    if not tasks.data or len(tasks.data) < 5:
        return

    t = tasks.data
    # Tasks 0,1 are always unlocked (Checklist, Upload)
    # Task 2 (Legal Review) unlocks when tasks 0 AND 1 are completed
    if t[0]["completed"] and t[1]["completed"] and t[2]["locked"]:
        supabase.table("submission_tasks").update({"locked": False}).eq("id", t[2]["id"]).execute()
        logger.info("Unlocked task: Legal Review", submission_id=submission_id)

    # Task 3 (Finance Review) unlocks when task 2 (Legal) is completed
    if t[2]["completed"] and t[3]["locked"]:
        supabase.table("submission_tasks").update({"locked": False}).eq("id", t[3]["id"]).execute()
        logger.info("Unlocked task: Finance Review", submission_id=submission_id)

    # Task 4 (Final Review) unlocks when tasks 2 AND 3 are completed
    if t[2]["completed"] and t[3]["completed"] and t[4]["locked"]:
        supabase.table("submission_tasks").update({"locked": False}).eq("id", t[4]["id"]).execute()
        logger.info("Unlocked task: Final Review", submission_id=submission_id)


# ===========================================
# Helper: File scan
# ===========================================

def _scan_file(file_content: bytes, file_name: str, file_type: str) -> str:
    """
    Basic file safety check. Reject invalid headers before independent scanning.
    Checks MIME type allowlist and file size.
    """
    if file_type not in ALLOWED_MIME_TYPES:
        logger.warning("File rejected: disallowed MIME type", file_name=file_name, file_type=file_type)
        return "rejected"

    if len(file_content) > MAX_FILE_SIZE:
        logger.warning("File rejected: too large", file_name=file_name, size=len(file_content))
        return "rejected"

    # Check for executable signatures in first bytes
    dangerous_signatures = [
        b"MZ",           # Windows PE
        b"\x7fELF",      # Linux ELF
        b"#!/",          # Shell script
        b"<?php",        # PHP
    ]
    header = file_content[:16]
    for sig in dangerous_signatures:
        if header.startswith(sig):
            logger.warning("File rejected: executable signature", file_name=file_name)
            return "rejected"

    return "pending"


# ===========================================
# Pipeline View
# ===========================================

@router.get("/pipeline")
async def get_pipeline_view(
    supabase: Client = Depends(get_request_supabase),
    user: dict = Depends(get_current_user),
):
    """
    Returns opportunities grouped by pipeline stage for Kanban view.
    Stages: discovered, qualified, drafting, review, submitted, tracking
    """
    try:
        # Load recent opportunities (last 90 days)
        from datetime import timedelta
        cutoff = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()

        opps_q = supabase.table("opportunities").select(
            "id, title, agency, fit_score, due_date, status, estimated_value, naics_code, source"
        ).gte("created_at", cutoff).order("fit_score", desc=True).limit(200)

        if user.get("role") != "admin":
            # Non-admins only see opps that have submissions they own
            pass  # will filter below via join
        opps = opps_q.execute().data or []

        # Load active submissions for the user
        sub_q = supabase.table("submissions").select(
            "id, opportunity_id, status, approval_status, title, due_date"
        )
        if user.get("role") != "admin":
            sub_q = sub_q.eq("owner_id", user["id"])
        subs = sub_q.execute().data or []

        sub_map: dict = {s["opportunity_id"]: s for s in subs}

        # Build pipeline stages
        stages: dict = {
            "discovered": [],
            "qualified": [],
            "drafting": [],
            "review": [],
            "submitted": [],
            "tracking": [],
        }

        for opp in opps:
            card = {
                "id": opp["id"],
                "title": opp.get("title", "Untitled"),
                "agency": opp.get("agency", ""),
                "fit_score": opp.get("fit_score"),
                "due_date": opp.get("due_date"),
                "estimated_value": opp.get("estimated_value"),
                "source": opp.get("source", ""),
                "submission_id": None,
                "submission_status": None,
            }

            sub = sub_map.get(opp["id"])
            if sub:
                card["submission_id"] = sub["id"]
                card["submission_status"] = sub["status"]
                s_status = sub["status"]
                a_status = sub.get("approval_status", "pending")
                if s_status == "submitted":
                    stages["submitted"].append(card)
                elif s_status in ("rejected", "cancelled"):
                    pass  # don't show
                elif a_status == "complete":
                    stages["review"].append(card)
                else:
                    stages["drafting"].append(card)
            else:
                opp_status = opp.get("status", "new")
                fit = opp.get("fit_score")
                if opp_status == "disqualified":
                    pass  # don't show disqualified
                elif fit is not None and fit >= 50:
                    stages["qualified"].append(card)
                else:
                    stages["discovered"].append(card)

        # Tracking: load recent follow-up statuses
        try:
            fups = supabase.table("follow_ups").select(
                "submission_id, status, portal_status"
            ).eq("status", "checked").limit(50).execute().data or []
            fup_sub_ids = {f["submission_id"] for f in fups}

            # Move submitted opps with active follow-ups to tracking
            new_submitted = []
            for card in stages["submitted"]:
                if card["submission_id"] in fup_sub_ids:
                    stages["tracking"].append(card)
                else:
                    new_submitted.append(card)
            stages["submitted"] = new_submitted
        except Exception:
            pass

        # Load pipeline config for display
        from ..workflows.pipeline import get_pipeline_config
        pipeline_cfg = get_pipeline_config()

        return {
            "stages": stages,
            "totals": {k: len(v) for k, v in stages.items()},
            "pipeline_config": pipeline_cfg,
        }

    except Exception as e:
        logger.error("Failed to build pipeline view", error=str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to load pipeline"
        )


# ===========================================
# CRUD Endpoints
# ===========================================

@router.get("", response_model=SubmissionListResponse)
async def list_submissions(
    status_filter: Optional[SubmissionStatus] = Query(None, alias="status"),
    approval_status: Optional[ApprovalStatus] = None,
    owner_id: Optional[str] = None,
    search: Optional[str] = None,
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=100),
    supabase: Client = Depends(get_request_supabase),
    user: dict = Depends(get_current_user)
):
    """List submissions with optional filters"""
    offset = (page - 1) * limit

    try:
        query = supabase.table("submissions").select(
            "*, opportunity:opportunities(id, title, external_ref, agency), owner:profiles(id, email, full_name)",
            count="exact"
        )

        if user.get("role") != "admin":
            query = query.eq("owner_id", user["id"])
        elif owner_id:
            query = query.eq("owner_id", owner_id)

        if status_filter:
            query = query.eq("status", status_filter.value)
        if approval_status:
            query = query.eq("approval_status", approval_status.value)
        if search:
            safe_search = search.replace(",", "").replace("(", "").replace(")", "").replace(".", "")
            query = query.ilike("title", f"%{safe_search}%")

        query = query.order("due_date", desc=False).range(offset, offset + limit - 1)

        response = query.execute()

        return SubmissionListResponse(
            success=True,
            data=response.data,
            total=response.count or len(response.data)
        )

    except Exception as e:
        logger.error("Failed to list submissions", error=str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to fetch submissions"
        )


@router.get("/{submission_id}", response_model=SubmissionResponse)
async def get_submission(
    submission_id: str,
    supabase: Client = Depends(get_request_supabase),
    user: dict = Depends(get_current_user)
):
    """Get a single submission with all related data"""
    try:
        response = supabase.table("submissions").select(
            "*, opportunity:opportunities(*), owner:profiles(*), files:submission_files(*), tasks:submission_tasks(*), handoffs:filing_handoffs(*)"
        ).eq("id", submission_id).single().execute()

        if not response.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Submission not found"
            )

        if user.get("role") != "admin" and response.data["owner_id"] != user["id"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to view this submission"
            )

        return response.data

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to get submission", submission_id=submission_id, error=str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to fetch submission"
        )


@router.post("", response_model=SubmissionResponse, status_code=status.HTTP_201_CREATED)
async def create_submission(
    submission: SubmissionCreate,
    supabase: Client = Depends(get_request_supabase),
    user: dict = Depends(require_officer)
):
    """Create a new submission workspace with default tasks and approval workflow"""
    try:
        opp = supabase.table("opportunities").select("id, title").eq("id", submission.opportunity_id).single().execute()
        if not opp.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Opportunity not found"
            )

        submission_data = submission.model_dump(mode="json")
        submission_data["owner_id"] = user["id"]
        submission_data["title"] = submission.title or opp.data["title"]

        submission_id = supabase.rpc("open_workspace", {"item": submission_data}).execute().data

        # The database trigger seeds both manual and automatic drafts atomically.
        logger.info("Submission created", id=submission_id, opportunity_id=submission.opportunity_id)

        return await get_submission(submission_id, supabase, user)

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to create submission", error=str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create submission"
        )


@router.patch("/{submission_id}", response_model=SubmissionResponse)
async def update_submission(
    submission_id: str,
    updates: SubmissionUpdate,
    supabase: Client = Depends(get_request_supabase),
    user: dict = Depends(get_current_user)
):
    """Update a submission"""
    try:
        existing = supabase.table("submissions").select("owner_id").eq("id", submission_id).single().execute()
        if not existing.data:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found")

        if user.get("role") != "admin" and existing.data["owner_id"] != user["id"]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized")

        update_data = {k: v.value if hasattr(v, 'value') else v for k, v in updates.model_dump().items() if v is not None}

        if update_data:
            supabase.table("submissions").update(update_data).eq("id", submission_id).execute()

        logger.info("Submission updated", id=submission_id, updates=list(update_data.keys()))
        return await get_submission(submission_id, supabase, user)

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to update submission", id=submission_id, error=str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update submission"
        )


# ===========================================
# Approval Workflow (sequential enforcement)
# ===========================================

@router.post("/{submission_id}/approve", response_model=BaseResponse)
async def approve_submission(submission_id: str, step: str, version: int, notes: Optional[str] = None,
                             supabase: Client = Depends(get_request_supabase),
                             user: dict = Depends(require_officer)):
    if step not in ("legal", "finance"):
        raise HTTPException(422, "Choose a review step")
    return _review(supabase, submission_id, version, step, notes)


@router.post("/{submission_id}/reject", response_model=BaseResponse)
async def reject_submission(submission_id: str, version: int, reason: str,
                            supabase: Client = Depends(get_request_supabase),
                            user: dict = Depends(require_officer)):
    return _review(supabase, submission_id, version, "reject", reason)


def _review(db, sid, version, step, text):
    try:
        db.rpc("review_package", {"sid": sid, "version_seen": version, "decision": step,
                                  "comment_text": text}).execute()
    except Exception:
        raise HTTPException(409, "Review blocked. Refresh the package and check approval order.") from None
    return BaseResponse(success=True)


def _package(db, sid):
    try:
        row = db.table("submissions").select(
            "*, opportunity:opportunities(external_ref), files:submission_files(*), links:submission_document_links(document:document_library(*))"
        ).eq("id", sid).single().execute().data
        def download(path):
            bucket, key = path.split("/", 1)
            return get_supabase_client().storage.from_(bucket).download(key)
        data, digest = build_package(row, download)
        return row, data, digest
    except Exception:
        raise HTTPException(409, "Check approvals, sections and scanned files. No filing was sent.") from None


@router.post("/{submission_id}/finalize")
async def finalize_submission(submission_id: str, dry_run: bool = False,
                              supabase: Client = Depends(get_request_supabase),
                              user: dict = Depends(require_officer)):
    row, _, digest = _package(supabase, submission_id)
    if dry_run:
        return {"success": True, "status": "simulated", "package_sha256": digest}
    try:
        result = get_supabase_client().rpc("prepare_filing", {
            "sid": submission_id, "version_seen": row["package_version"],
            "digest": digest, "actor": user["id"]
        }).execute().data
        handoff = result[0] if isinstance(result, list) else result
        return {"success": True, "status": handoff["state"], "run_id": handoff["id"]}
    except Exception:
        raise HTTPException(409, "Refresh and reconcile existing runs. No portal request was sent.") from None


@router.get("/{submission_id}/package")
async def download_package(submission_id: str, supabase: Client = Depends(get_request_supabase),
                           user: dict = Depends(require_officer)):
    row, data, digest = _package(supabase, submission_id)
    handoffs = supabase.table("filing_handoffs").select("id").eq("submission_id", submission_id).eq(
        "package_version", row["package_version"]).eq("package_sha256", digest).eq(
        "prepared_by", user["id"]).eq("state", "prepared").execute().data
    if not handoffs:
        raise HTTPException(409, "Only the preparer can download a pending package")
    return Response(data, media_type="application/zip", headers={
        "Cache-Control": "no-store", "Content-Disposition": 'attachment; filename="proposal.zip"'})


class Receipt(BaseModel):
    reference: str
    handoff_id: uuid.UUID
    package_sha256: str


@router.post("/{submission_id}/receipt")
async def report_receipt(submission_id: str, payload: Receipt, verify: bool = False,
                         supabase: Client = Depends(get_request_supabase),
                         user: dict = Depends(require_officer)):
    if verify and user["role"] != "admin":
        raise HTTPException(403, "A separate administrator must verify the portal receipt")
    try:
        handoff = supabase.table("filing_handoffs").select("*").eq(
            "submission_id", submission_id).eq("id", str(payload.handoff_id)).single().execute().data
        reference = payload.reference.strip()
        if handoff["package_sha256"] != payload.package_sha256 or not 3 <= len(reference) <= 200:
            raise ValueError("Receipt or package mismatch")
        if not verify:
            supabase.rpc("record_receipt", {"hid": handoff["id"], "reference_text": reference}).execute()
            return {"success": True, "status": "needs_review"}
        row, _, digest = _package(supabase, submission_id)
        if digest != payload.package_sha256 or reference != handoff["receipt"]:
            raise ValueError("Receipt or package mismatch")
        event = receipt_event(row, handoff, user["id"])
        get_supabase_client().rpc("confirm_filing", {
            "hid": handoff["id"], "actor": user["id"], "event": event,
            "signature": sign_audit_log(event)
        }).execute()
        return {"success": True, "status": "confirmed"}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(409, "Receipt not verified. Refresh and reconcile with the portal.") from None


@router.patch("/{submission_id}/tasks/{task_id}", response_model=BaseResponse)
async def update_task(
    submission_id: str,
    task_id: str,
    completed: bool,
    supabase: Client = Depends(get_request_supabase),
    user: dict = Depends(get_current_user)
):
    """Update a submission task. Auto-unlocks dependent tasks when prerequisites are met."""
    try:
        submission = supabase.table("submissions").select("owner_id").eq("id", submission_id).single().execute()
        if not submission.data:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found")

        if user.get("role") != "admin" and submission.data["owner_id"] != user["id"]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized")

        task = supabase.table("submission_tasks").select("locked, submission_id").eq("id", task_id).single().execute()
        if not task.data:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
        if task.data.get("submission_id") != submission_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Task does not belong to this submission")
        if task.data["locked"]:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This task is locked")

        supabase.table("submission_tasks").update({
            "completed": completed,
            "completed_by": user["id"] if completed else None,
            "completed_at": datetime.now(timezone.utc).isoformat() if completed else None
        }).eq("id", task_id).execute()

        # Auto-unlock dependent tasks
        await _unlock_dependent_tasks(submission_id, supabase)

        return BaseResponse(success=True, message="Task updated")

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to update task", error=str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update task"
        )


# ===========================================
# File Upload (with safety scan)
# ===========================================




@router.get("/{submission_id}/files/{file_id}")
def download_submission_file(submission_id: uuid.UUID, file_id: uuid.UUID,
                             supabase: Client = Depends(get_request_supabase),
                             user: dict = Depends(require_officer)):
    # Resolve access through the user's scoped client before any service-role object read.
    sid = str(submission_id)
    rows = (supabase.table("submissions").select("owner_id").eq("id", sid).execute().data)
    if not rows or (rows[0]["owner_id"] != user["id"] and user["role"] != "admin"):
        raise HTTPException(404, "Attachment unavailable")
    files = (supabase.table("submission_files")
             .select("storage_path,scan_status,file_size,content_sha256")
             .eq("submission_id", sid).eq("id", str(file_id)).execute().data)
    if not files:
        raise HTTPException(404, "Attachment unavailable")

    def read(path):
        bucket, key = path.split("/", 1)
        return get_supabase_client().storage.from_(bucket).download(key)

    try:
        body = verified_attachment(sid, files[0], read)
    except (ValueError, TypeError, KeyError):
        raise HTTPException(409, "Attachment requires verification") from None
    except Exception:
        raise HTTPException(503, "Private storage unavailable") from None
    return Response(body, media_type="application/octet-stream", headers={
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        "Content-Disposition": "attachment"})


@router.post("/{submission_id}/files", status_code=status.HTTP_201_CREATED)
async def upload_submission_file(
    submission_id: str,
    file: UploadFile = File(...),
    supabase: Client = Depends(get_request_supabase),
    user: dict = Depends(require_officer),
):
    """
    Upload a file to a submission with safety scanning.
    Rejects executables and files exceeding 50 MB.
    """
    try:
        submission = (
            supabase.table("submissions")
            .select("id, owner_id, status, handoffs:filing_handoffs(id)")
            .eq("id", submission_id)
            .single()
            .execute()
        )
        if not submission.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Submission not found",
            )

        if (
            user.get("role") != "admin"
            and submission.data["owner_id"] != user["id"]
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to upload files to this submission",
            )

        if submission.data.get("status") == "submitted" or submission.data.get("handoffs"):
            raise HTTPException(409, "Filing frozen. Reconcile before adding attachments.")

        # Read in chunks to enforce size limit without buffering unbounded data
        chunks = []
        total_size = 0
        while True:
            chunk = await file.read(8192)
            if not chunk:
                break
            total_size += len(chunk)
            if total_size > MAX_FILE_SIZE:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="File too large. Maximum size is 50 MB.",
                )
            chunks.append(chunk)
        file_content = b"".join(chunks)
        file_size = total_size

        if file_size == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="File is empty.",
            )

        # Sanitize filename: strip path components to prevent path traversal
        raw_name = file.filename or "untitled"
        file_name = Path(raw_name).name.lstrip(".")  # strip ../ and leading dots
        if not file_name:
            file_name = "untitled"
        file_type = file.content_type or "application/octet-stream"

        # Run safety scan
        scan_status = _scan_file(file_content, file_name, file_type)
        if scan_status == "rejected":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"File rejected: disallowed type ({file_type}) or size exceeds limit",
            )

        stored = store_private("submission-files", submission_id, file_content, file_type)

        record_data = {
            "submission_id": submission_id,
            "file_name": file_name,
            "file_size": file_size,
            "file_type": file_type,
            **stored,
            "uploaded_by": user["id"],
        }

        result = get_supabase_client().table("submission_files").insert(record_data).execute()

        if not result.data:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to create file record",
            )

        logger.info("Submission file created", submission_id=submission_id, file_id=result.data[0].get("id"), scan=stored["scan_status"])

        return result.data[0]

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to upload file", submission_id=submission_id, error=str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to upload file",
        )


# ===========================================
# Opportunity Update Propagation
# ===========================================

@router.post("/{submission_id}/sync-opportunity", response_model=BaseResponse)
async def sync_opportunity_updates(
    submission_id: str,
    supabase: Client = Depends(get_request_supabase),
    user: dict = Depends(get_current_user)
):
    """
    Sync latest opportunity data into this submission.
    Picks up deadline changes, status updates, amendments from the source.
    """
    try:
        submission = (
            supabase.table("submissions")
            .select("id, opportunity_id, due_date, owner_id")
            .eq("id", submission_id)
            .single()
            .execute()
        )
        if not submission.data:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found")

        if user.get("role") != "admin" and submission.data["owner_id"] != user["id"]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized")

        opp = (
            supabase.table("opportunities")
            .select("due_date, status, title, agency, estimated_value")
            .eq("id", submission.data["opportunity_id"])
            .single()
            .execute()
        )
        if not opp.data:
            return BaseResponse(success=False, message="Opportunity not found")

        changes = {}
        opp_due = str(opp.data["due_date"])
        sub_due = str(submission.data["due_date"])
        if opp_due != sub_due:
            changes["due_date"] = opp_due

        if changes:
            supabase.table("submissions").update(changes).eq("id", submission_id).execute()

            # Create a notification about the change
            try:
                supabase.table("notifications").insert({
                    "user_id": submission.data["owner_id"],
                    "title": "Opportunity Updated",
                    "body": f"Deadline changed from {sub_due} to {opp_due} for {opp.data.get('title', 'opportunity')}",
                    "type": "deadline",
                    "priority": "high",
                    "entity_type": "submission",
                    "entity_id": submission_id,
                }).execute()
            except Exception:
                pass

            logger.info("Submission synced with opportunity", submission_id=submission_id, changes=changes)
            return BaseResponse(success=True, message=f"Updated: {', '.join(changes.keys())}")

        return BaseResponse(success=True, message="Already up to date")

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to sync opportunity", submission_id=submission_id, error=str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to sync opportunity updates"
        )


# ===========================================
# AI Proposal Generation
# ===========================================

class GenerateSectionRequest(BaseModel):
    section: str
    provider: Optional[str] = None


class GenerateProposalRequest(BaseModel):
    sections: Optional[List[str]] = None  # None = all sections
    provider: Optional[str] = None


@router.post("/{submission_id}/generate-section")
async def generate_proposal_section(
    submission_id: str,
    req: GenerateSectionRequest,
    supabase: Client = Depends(get_request_supabase),
    user: dict = Depends(require_officer),
):
    """
    (Re)generate a single proposal section using AI.
    Returns the generated text for immediate display/editing.
    """
    from ..ai.proposal_generator import generate_section, SECTION_NAMES
    from ..routers.company_profile import get_company_profile

    if req.section not in SECTION_NAMES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown section '{req.section}'. Valid: {SECTION_NAMES}",
        )

    submission = (
        supabase.table("submissions")
        .select("id, owner_id, opportunity_id, proposal_sections, package_version")
        .eq("id", submission_id)
        .single()
        .execute()
    )
    if not submission.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found")

    if user.get("role") != "admin" and submission.data["owner_id"] != user["id"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized")

    opp = (
        supabase.table("opportunities")
        .select("*")
        .eq("id", submission.data["opportunity_id"])
        .single()
        .execute()
    )
    if not opp.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Opportunity not found")

    profile = get_company_profile()

    try:
        content = await generate_section(req.section, opp.data, profile, provider=req.provider)
    except Exception as e:
        logger.error("Section generation failed", section=req.section, kind=type(e).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI generation unavailable. Previous proposal preserved.",
        )

    if not isinstance(content, str) or not content.strip():
        raise HTTPException(503, "Empty proposal response. Previous proposal preserved.")
    sections = dict(submission.data.get("proposal_sections") or {})
    sections[req.section] = {"content": content, "status": "generated"}
    save_sections(submission_id, submission.data["package_version"], sections, supabase, user)

    logger.info("Proposal section generated", submission_id=submission_id, section=req.section)
    return {"section": req.section, "content": content, "status": "generated"}


@router.post("/{submission_id}/generate-proposal")
async def generate_full_proposal(
    submission_id: str,
    req: GenerateProposalRequest,
    supabase: Client = Depends(get_request_supabase),
    user: dict = Depends(require_officer),
):
    """
    Generate all (or selected) proposal sections in one call.
    Persist only a complete response at the requested revision.
    Returns a map of section → {content, status}.
    """
    from ..ai.proposal_generator import generate_full_proposal as _gen_full, SECTION_NAMES
    from ..routers.company_profile import get_company_profile

    submission = (
        supabase.table("submissions")
        .select("id, owner_id, opportunity_id, proposal_sections, package_version")
        .eq("id", submission_id)
        .single()
        .execute()
    )
    if not submission.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found")

    if user.get("role") != "admin" and submission.data["owner_id"] != user["id"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized")

    opp = (
        supabase.table("opportunities")
        .select("*")
        .eq("id", submission.data["opportunity_id"])
        .single()
        .execute()
    )
    if not opp.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Opportunity not found")

    profile = get_company_profile()
    target_sections = SECTION_NAMES if req.sections is None else req.sections
    if (not target_sections or len(target_sections) != len(set(target_sections))
            or any(key not in SECTION_NAMES for key in target_sections)):
        raise HTTPException(422, "Select valid, distinct proposal sections")

    try:
        results = await _gen_full(opp.data, profile, sections=target_sections, provider=req.provider)
    except Exception as e:
        logger.error("Full proposal generation failed", submission_id=submission_id, kind=type(e).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI generation unavailable. Previous proposal preserved.",
        )

    if not results or set(results) != set(target_sections) or any(
        not isinstance(value, dict) or value.get("status") != "generated"
        or not isinstance(value.get("content"), str) or not value["content"].strip()
        for value in results.values()
    ):
        raise HTTPException(503, "Incomplete proposal. Previous proposal preserved.")
    sections = {**(submission.data.get("proposal_sections") or {}), **results}
    save_sections(submission_id, submission.data["package_version"], sections, supabase, user)

    logger.info("Full proposal generated", submission_id=submission_id, sections=list(results.keys()))
    return {"sections": results, "status": "complete"}

@router.patch("/{submission_id}/sections")
def save_sections(submission_id: str, version: int, sections: dict,
                  supabase: Client = Depends(get_request_supabase),
                  user: dict = Depends(require_officer)):
    if not sections or any(not isinstance(v, dict) or not isinstance(v.get("content"), str)
                           or not v["content"].strip() for v in sections.values()):
        raise HTTPException(422, "Resolve empty sections before saving")
    try:
        result = supabase.table("submissions").update({"proposal_sections": sections}).eq(
            "id", submission_id).eq("package_version", version).execute()
        if not result.data:
            raise ValueError()
    except Exception:
        raise HTTPException(409, "Version changed or frozen. Refresh before editing.") from None
    return {"success": True}
