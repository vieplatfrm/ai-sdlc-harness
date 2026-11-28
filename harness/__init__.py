"""Agentic SDLC harness: config, gates, validators, hooks and audit."""
from pathlib import Path

HARNESS_DIR = Path(__file__).resolve().parent
PLUGIN_ROOT = HARNESS_DIR.parent
__version__ = "1.2.0"
