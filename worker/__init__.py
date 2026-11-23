"""Headless Sheets-polling worker package for MangaGitFlow.

All mutations to canonical master JSON and Working Draft MUST go through
the existing MangaGitFlow HTTP API (server/index.mjs). Never write directly
to master/script.json or .manga/working-draft.json from Python.
"""
