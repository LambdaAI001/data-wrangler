"""Bella: enterprise data analysis agent."""

import os

__version__ = "0.1.0"

# Haystack sends usage telemetry to a third party by default, and at import time writes
# ~/.haystack, which fails for our non-root container user (it has no home directory).
# Opt out before anything imports haystack; this package is always imported first.
os.environ.setdefault("HAYSTACK_TELEMETRY_ENABLED", "False")
