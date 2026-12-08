"""The lead-followup Lambda's tests stand in fakes for its outside services (database, Aircall, SmartMoving ...).

Each test file installs its fakes (_STUBS) only while it imports the code under test, then puts the real modules
back (and the import path as it was), so the backend's tests that run later in the same session never see them.
While the file's own tests run, the same fakes are installed again (code may import them when it runs).
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def _lead_followup_stubs(request, monkeypatch):
    # The Lambda's own folder (its config, database and services) and the repo's libs, for these tests only.
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.syspath_prepend(str(ROOT / 'lead-followup'))
    for name, stub in getattr(request.module, '_STUBS', {}).items():
        monkeypatch.setitem(sys.modules, name, stub)
