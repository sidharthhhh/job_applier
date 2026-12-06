"""
Diagnostic script to check the contents of wf_applied_jobs in MongoDB.
"""
from typing import Any

from pymongo import MongoClient

from engine.core.log import get_logger

log = get_logger(__name__)

client: MongoClient[dict[str, Any]] = MongoClient("mongodb://localhost:27017")
db = client["linkedin_scraper"]
col = db["wf_applied_jobs"]

total = col.count_documents({})
applied_ok = col.count_documents({"status": "applied"})
already_applied = col.count_documents({"status": "already_applied"})
external_ats = col.count_documents({"status": "external_ats"})
failed = col.count_documents({"status": "failed"})
closed = col.count_documents({"status": "closed"})

log.info("=" * 50)
log.info(f"Total records in wf_applied_jobs: {total}")
log.info(f"  - status 'applied'        : {applied_ok}")
log.info(f"  - status 'already_applied': {already_applied}")
log.info(f"  - status 'external_ats'   : {external_ats}")
log.info(f"  - status 'failed'         : {failed}")
log.info(f"  - status 'closed'         : {closed}")
log.info("=" * 50)

log.info("\nRecent 10 applications in MongoDB:")
for doc in col.find().sort("applied_at", -1).limit(10):
    t = doc.get("title", "")
    c = doc.get("company", "")
    s = doc.get("status", "")
    m = doc.get("message", "")
    dt = doc.get("applied_at", "")
    log.info(f"[{s}] {t} @ {c} | msg: {m} | time: {dt}")
