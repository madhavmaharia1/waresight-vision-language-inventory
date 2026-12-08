"""FastAPI backend for the WareSight web frontend.

The package is intentionally thin: it reuses the tracker, pipeline, agent and database modules
that the CLI uses, and only adds HTTP concerns (auth, serialization, SSE, media).
"""
