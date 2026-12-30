"""
Job Applier MCP server launcher (optional, UNDER TESTING): what Antigravity, Claude Desktop or Claude Code start.
Needs `pip install -r requirements-mcp.txt`; not part of the Docker image.

    C:\\path\\to\\job_applier\\.venv\\Scripts\\python.exe C:\\path\\to\\job_applier\\mcp_server.py --profile devops

Works from any folder (AI apps don't set one). Setup steps: assets/docs/MCP.md.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from engine.mcp.server import main

if __name__ == "__main__":
    main()
