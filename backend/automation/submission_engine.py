"""Deterministic, bounded export. Never contacts a portal or an AI provider."""
import hashlib
import io
import json
import re
from zipfile import ZipFile, ZipInfo

MAX_PACKAGE = 50 * 1024 * 1024


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verified_attachment(submission_id, item, download, remaining=MAX_PACKAGE, *, library=False):
    """Bind private reads to the expected bucket, owner, scan result and immutable digest."""
    path = item["storage_path"]
    prefix = "submission-files/" + submission_id + "/"
    if library:
        prefix = "document-library/" + item["uploaded_by"] + "/"
    if (item["scan_status"] != "clean" or not path.startswith(prefix)
            or not re.fullmatch("[0-9a-f]{32}", path[len(prefix):])
            or not 0 < item["file_size"] <= remaining):
        raise ValueError("Unverified attachment")
    body = download(path)
    if len(body) != item["file_size"] or sha(body) != item["content_sha256"]:
        raise ValueError("Attachment changed")
    return body


def build_package(row, download):
    if row["approval_status"] != "complete" or row["status"] in ("submitted", "rejected"):
        raise ValueError("Review required")
    files = sorted(row.get("files") or [], key=lambda item: item["id"])
    for link in row.get("links") or []:
        doc = link["document"]
        if not doc or not doc.get("uploaded_by"):
            raise ValueError("Missing linked document")
        files.append(dict(doc, library=True))
    files.sort(key=lambda item: item["id"])
    sections = row.get("proposal_sections") or {}
    if not files and not sections:
        raise ValueError("Empty package")
    if not isinstance(sections, dict) or any(
        not isinstance(v, dict) or v.get("status") != "generated" or
        not isinstance(v.get("content"), str) or not v["content"].strip()
        for v in sections.values()
    ):
        raise ValueError("Incomplete proposal")
    ref = row["opportunity"]["external_ref"]
    manifest = {k: row[k] for k in ("id", "package_version", "title", "portal", "due_date")}
    manifest.update(reference=ref, files=[])
    data = io.BytesIO()
    proposal = encode(sections)
    remaining = MAX_PACKAGE - len(proposal)
    if remaining < 0 or len(files) > 100:
        raise ValueError("Oversized package")
    with ZipFile(data, "w") as archive:
        archive.writestr(ZipInfo("proposal.json"), proposal)
        for item in files:
            body = verified_attachment(row["id"], item, download, remaining, library=item.get("library", False))
            remaining -= len(body)
            filename = re.sub(r"[^a-zA-Z0-9_.-]", "_", item["file_name"])[:140]
            dest = f"files/{len(manifest['files']) + 1}-{filename}"
            manifest["files"].append(dict(path=dest, size=len(body), sha256=sha(body)))
            archive.writestr(ZipInfo(dest), body)
        manifest["proposal_sha256"] = sha(proposal)
        archive.writestr(ZipInfo("manifest.json"), encode(manifest))
    body = data.getvalue()
    return body, sha(body)


def receipt_event(row, handoff, reviewer):
    if (handoff["state"] != "needs_review" or not (handoff.get("receipt") or "").strip()
            or handoff["reported_by"] == reviewer or handoff["submission_id"] != row["id"]
            or handoff["package_version"] != row["package_version"]):
        raise ValueError("Independent verification required")
    return dict(submission_id=row["id"], submission_ref=row["opportunity"]["external_ref"],
                portal=row["portal"], action="MANUAL_RECEIPT", status="CONFIRMED",
                receipt_id=handoff["receipt"], created_by=reviewer,
                metadata=dict(version=1, handoff_id=handoff["id"],
                              package_sha256=handoff["package_sha256"],
                              reported_by=handoff["reported_by"], package_version=row["package_version"]))
