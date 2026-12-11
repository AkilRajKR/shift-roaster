"""Vercel entrypoint for the ShiftFlow web edition (the desktop app starts with `python -m shiftsync`)."""

from shiftsync_web.server import app

__all__ = ["app"]
