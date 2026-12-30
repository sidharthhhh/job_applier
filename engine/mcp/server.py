"""
engine/mcp/server.py — Job Applier as an MCP server: Antigravity, Claude Code or Claude Desktop can read your saved
jobs, applications, emails, replies, companies and referral asks, and label which jobs fit you.

    python -m engine.mcp --profile devops          # what the AI app starts (stdio); see assets/docs/MCP.md
    job-applier-mcp --profile devops               # the same, once installed (pip install -e .)

UNDER TESTING. Optional: nothing else in Job Applier uses this, and CI installs and the Docker image leave it out.
It needs `pip install -r requirements-mcp.txt`; without it the rest of the app works as before, and this command
only says how to install it.

Read-only, except save_label. There is no tool that sends an email, applies, posts or deletes anything.
Emails and phone numbers are masked unless MCP_SHOW_CONTACTS=true in your profile.env.
The protocol runs on stdin/stdout, so every log line goes to stderr.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any


def _logs_to_stderr() -> None:
    """stdout carries the protocol: the app's console log is moved to stderr before anything logs."""
    import engine.core.log as L

    L._Console.stream = property(lambda self: sys.stderr)  # type: ignore[assignment,method-assign]


class Ctx:
    """The profile's settings and a lazy database connection."""

    def __init__(self, profile: str | None):
        from engine.core.config import Config

        Config.load(profile)
        self.cfg = Config
        self.profile = Config.PROFILE_NAME or "default"
        self._db: Any = None

    @property
    def db(self):
        if self._db is None:
            from pymongo import MongoClient

            client: Any = MongoClient(self.cfg.MONGO_URI, serverSelectionTimeoutMS=5000)
            client.admin.command("ping")
            self._db = client[self.cfg.MONGO_DB]
        return self._db

    @property
    def show(self) -> bool:
        return str(self.cfg.setting("MCP_SHOW_CONTACTS", "false")).strip().lower() in ("1", "true", "yes", "on")

    @property
    def exports(self) -> str:
        from engine.core.paths import data_path
        return data_path("exports")

    @property
    def companies(self) -> str:
        from engine.research.config import CompanyIntelConfig
        return CompanyIntelConfig.COLLECTION


INSTRUCTIONS = (
    "Job Applier: the user's own job-hunt data, saved locally by their bots (Naukri, Wellfound, LinkedIn hiring "
    "posts, career-site applications, LinkedIn cold emails and replies, Company Intel, Referral Radar). Start with "
    "profile_facts and overview. search_jobs lists jobs from every source (ids like naukri:123, wellfound:456, "
    "linkedin:<id>); get_job gives the full text. When asked whether jobs fit, compare them with profile_facts and "
    "call save_label with a short reason: those labels become the user's evaluation set. Nothing here sends, applies "
    "or posts: suggest the matching job-applier command instead. Emails and phone numbers are masked unless the user "
    "turned that off; never ask for them."
)


def build(ctx: Ctx):
    from mcp.server.mcpserver import MCPServer
    from mcp.types import ToolAnnotations

    from engine.mcp import data as D

    server: Any = MCPServer(name="job-applier", title="Job Applier", instructions=INSTRUCTIONS, version="1.0")
    ro = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)

    def safe(call) -> dict:
        try:
            return call()
        except Exception as err:            # a clear message for the AI, never a crash of the server
            return {"error": f"{type(err).__name__}: {str(err)[:200]}",
                    "hint": "Is MongoDB running? (docker start mongodb)"}

    @server.tool(annotations=ro)
    def profile_facts() -> dict:
        """The user's role, skills, experience, target roles, location and notice period (no contact details)."""
        return D.profile_facts(ctx.cfg)

    @server.tool(annotations=ro)
    def overview() -> dict:
        """Counts across every source: jobs saved, applications by platform, LinkedIn emails and replies,
        referral asks and job labels."""
        return safe(lambda: D.overview(ctx.db, ctx.profile))

    @server.tool(annotations=ro)
    def search_jobs(source: str = "all", query: str = "", days: int = 30, applied: str = "any", limit: int = 20,
                    offset: int = 0) -> dict:
        """Saved jobs, newest first. source: all | naukri | wellfound | linkedin (hiring posts). query: words in
        the title, company or text. days: posted in the last N days (0 = any). applied: any | yes | no.
        limit up to 50; use next_offset for more. Each job shows its application status and label."""
        return safe(lambda: D.search_jobs(ctx.db, ctx.profile, source, query, days, applied, limit, offset, ctx.show))

    @server.tool(annotations=ro)
    def get_job(job_id: str) -> dict:
        """One job in full by its id from search_jobs (naukri:123, wellfound:456, linkedin:<id>): description or
        post text, salary, experience, application status, links and label."""
        return safe(lambda: D.get_job(ctx.db, ctx.profile, job_id, ctx.show))

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True,
                                             open_world_hint=False))
    def save_label(job_id: str, fit: bool, reason: str) -> dict:
        """Record whether a job fits the user (fit true / false) with a one-line reason, e.g. "DevOps, 1-3 years,
        AWS + Kubernetes: fits". Saving again replaces the label. These labels are the user's evaluation set."""
        return safe(lambda: D.save_label(ctx.db, ctx.profile, job_id, fit, reason, "mcp"))

    @server.tool(annotations=ro)
    def list_labels(limit: int = 50, offset: int = 0) -> dict:
        """The job labels saved so far (fit / not fit with reasons) and their totals."""
        return safe(lambda: D.list_labels(ctx.db, ctx.profile, limit, offset))

    @server.tool(annotations=ro)
    def applications(source: str = "all", status: str = "", days: int = 30, limit: int = 20) -> dict:
        """Applications, newest first. source: all | naukri | wellfound | career_sites. status: e.g. applied,
        external_ats, failed (empty = all). days: last N days (0 = any)."""
        return safe(lambda: D.applications(ctx.db, ctx.profile, source, status, days, limit))

    @server.tool(annotations=ro)
    def linkedin_outreach(days: int = 30, replied_only: bool = False, limit: int = 20) -> dict:
        """Cold emails the LinkedIn bot sent from hiring posts (addresses masked), with reply status and the
        all-time reply rate."""
        return safe(lambda: D.linkedin_outreach(ctx.db, days, replied_only, limit, ctx.show))

    @server.tool(annotations=ro)
    def replies(days: int = 60, limit: int = 20) -> dict:
        """Replies people sent to those emails: who, subject, a short preview, when (automatic answers left out)."""
        return safe(lambda: D.replies(ctx.db, days, limit, ctx.show))

    @server.tool(annotations=ro)
    def company(name: str) -> dict:
        """What Company Intel saved about a company (name or domain): what it does, team size, location, stage,
        funding, founders' names and titles, open roles (fits_you marks the ones matching the user) and published
        emails (masked)."""
        return safe(lambda: D.company(ctx.db, ctx.companies, name, ctx.show))

    @server.tool(annotations=ro)
    def referral_asks(status: str = "", limit: int = 20) -> dict:
        """Referral Radar's asks, best score first: first name, title, company, score, reasons, roles, status.
        status: drafted, sent, replied, referred, interview, expired… (empty = all)."""
        return safe(lambda: D.referral_asks(ctx.db, ctx.profile, status, limit))

    @server.tool(annotations=ro)
    def list_exports() -> dict:
        """The CSV files the runs wrote in exports/ (leads, apply links, referrals, replies…)."""
        return safe(lambda: D.list_exports(ctx.exports))

    @server.tool(annotations=ro)
    def read_export(file: str, query: str = "", offset: int = 0, limit: int = 20) -> dict:
        """Rows of one CSV from list_exports (file name only), optionally filtered by words; contacts masked."""
        return safe(lambda: D.read_export(ctx.exports, file, query, offset, limit, ctx.show))

    return server


MISSING = ("[job-applier-mcp] The AI assistant (MCP server) is optional, under testing, and isn't installed.\n"
           "  Install it:  .venv\\Scripts\\python.exe -m pip install -r requirements-mcp.txt\n"
           "  Setup steps: assets/docs/MCP.md. Nothing else in Job Applier needs it.\n")


def main(argv: list[str] | None = None) -> None:
    try:
        import mcp  # noqa: F401  (optional package: requirements-mcp.txt)
    except ImportError:
        sys.stderr.write(MISSING)
        raise SystemExit(1) from None
    _logs_to_stderr()
    p = argparse.ArgumentParser(prog="job-applier-mcp", description="Job Applier MCP server (stdio)")
    p.add_argument("--profile", default=os.environ.get("JOB_APPLIER_PROFILE") or None,
                   help="profiles/<name>/profile.env to use (or JOB_APPLIER_PROFILE)")
    args = p.parse_args(argv)
    ctx = Ctx(args.profile)
    sys.stderr.write(f"[job-applier-mcp] profile {ctx.profile}, database {ctx.cfg.MONGO_DB}: ready on stdio\n")
    build(ctx).run("stdio")


if __name__ == "__main__":
    main()
