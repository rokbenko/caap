"""The guard in conftest.py: a test that reaches for real hardware fails instead of switching it on."""

import pytest


def test_no_test_can_open_a_camera():
    cv2 = pytest.importorskip("cv2")
    with pytest.raises(OSError, match="real camera"):
        cv2.VideoCapture(0)


def test_no_test_can_open_a_serial_port():
    serial = pytest.importorskip("serial")
    with pytest.raises(OSError, match="real serial port"):
        serial.Serial("COM3", timeout=0.1)
