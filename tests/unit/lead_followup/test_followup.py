"""Unit tests for followup qualification logic and timezone window calculation."""

import sys
import pytest
import os
from unittest.mock import MagicMock, patch
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

# Mock heavy dependencies before importing followup
_STUBS = {name: MagicMock() for name in ('database', 'libs.aircall', 'libs.smartmoving')}
_REAL = {name: sys.modules.get(name) for name in _STUBS}
_PATH = list(sys.path)
sys.modules.update(_STUBS)

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "lead-followup"))

from services.followup import _should_send_sms, compute_utc_window

# The real modules go back at once, so later test files never see these fakes; the conftest installs
# the same fakes again while this file's tests run.
for _name, _module in _REAL.items():
    if _module is None:
        sys.modules.pop(_name, None)
    else:
        sys.modules[_name] = _module
sys.path[:] = _PATH


class TestShouldSendSms:

    def test_priority_0_status_0(self):
        assert _should_send_sms("Priority 0", 0) is True

    def test_priority_0_status_1(self):
        assert _should_send_sms("Priority 0", 1) is True

    def test_priority_0_status_3(self):
        assert _should_send_sms("Priority 0", 3) is True

    def test_priority_0_status_2_rejected(self):
        assert _should_send_sms("Priority 0", 2) is False

    def test_empty_status_qualifies(self):
        assert _should_send_sms("", 0) is True

    def test_none_status_qualifies(self):
        assert _should_send_sms(None, 1) is True

    def test_other_priority_rejected(self):
        assert _should_send_sms("Priority 1", 0) is False


class TestTimezoneWindow:
    """Test that compute_utc_window converts 6 PM local to correct UTC."""

    @staticmethod
    def local_hour(moment, zone):
        """The window's UTC time as a clock in zone: 6 PM in summer and in winter alike."""
        from datetime import timezone
        from zoneinfo import ZoneInfo
        return moment.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(zone)).hour

    @pytest.mark.parametrize("zone", ["America/New_York", "America/Los_Angeles", "America/Chicago"])
    def test_window_is_6pm_local(self, zone):
        ws, we = compute_utc_window(zone, days_back=1)
        assert self.local_hour(ws, zone) == 18
        assert self.local_hour(we, zone) == 18
        assert we - ws == timedelta(days=1)

    def test_days_back_2_shifts_window(self):
        """days_back=2 should shift window one more day back."""
        ws1, we1 = compute_utc_window("America/New_York", days_back=1)
        ws2, we2 = compute_utc_window("America/New_York", days_back=2)
        assert we1 - we2 == timedelta(days=1)
        assert ws1 - ws2 == timedelta(days=1)

    def test_window_is_24_hours(self):
        """Window should always be exactly 24 hours."""
        for tz in ["America/New_York", "America/Los_Angeles", "America/Chicago", "Europe/London"]:
            ws, we = compute_utc_window(tz, days_back=1)
            assert we - ws == timedelta(days=1), f"Failed for {tz}"

    def test_null_timezone_defaults_to_new_york(self):
        """None timezone should use America/New_York fallback."""
        ws, we = compute_utc_window(None, days_back=1)
        assert self.local_hour(ws, "America/New_York") == 18
