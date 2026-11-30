"""Multiwfn integration: local wavefunction analysis for Gaussian results.

The package is deliberately thin around the third-party ``Multiwfn.exe``:

* :mod:`locator`  – is a usable installation configured?
* :mod:`recipe`   – menu scripts recorded against a real build
* :mod:`runner`   – subprocess plumbing (no shell, timeout, keyword checks)
* :mod:`artifacts`– cube/CP/charge parsing
* :mod:`fchk`     – ``%chk`` → remote ``formchk`` → local ``.fchk``
* :mod:`service`  – the single entry point used by both the UI and the agent
"""

from __future__ import annotations

from .locator import (
    CITATION_TEXT,
    OFFICIAL_SITE,
    UNAVAILABLE_TEXT,
    MultiwfnInfo,
    MultiwfnUnavailable,
    probe,
)

__all__ = [
    "CITATION_TEXT",
    "OFFICIAL_SITE",
    "UNAVAILABLE_TEXT",
    "MultiwfnInfo",
    "MultiwfnUnavailable",
    "probe",
]
