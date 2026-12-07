"""
main.py
`python main.py ...` = `job-applier ...` (kept for Docker, scheduled tasks and old habits).
"""

from engine.cli import cli

if __name__ == "__main__":
    cli()
