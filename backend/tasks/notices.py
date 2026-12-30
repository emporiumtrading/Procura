"""Compare a source notice with the prior source record, never an internal bid disposition."""
from datetime import date, timedelta


def query_window(raw):
    posted = date.fromisoformat(raw["postedDate"][:10])
    return {"noticeid": raw["noticeId"], "postedFrom": posted.strftime("%m/%d/%Y"),
            "postedTo": min(date.today(), posted + timedelta(days=364)).strftime("%m/%d/%Y"),
            "limit": 10}


def compare_notice(old, records):
    matching = [r for r in records if r.get("noticeId") and r["noticeId"] == old.get("noticeId")]
    if len(matching) != 1:
        return {"status": "unavailable", "changed": False}, None
    current = matching[0]
    fields = ("type", "responseDeadLine", "active", "archiveDate", "solicitationNumber",
              "title", "description", "resourceLinks", "modifiedDate")
    changed = [k for k in fields if old.get(k) != current.get(k)]
    return {"status": "changed" if changed else "unchanged", "changed": bool(changed),
            "analysis": "Changed notice fields: " + ", ".join(changed) if changed else None}, current
