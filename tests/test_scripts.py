# coding=utf-8
"""Running scripts with a sudo password: it must not stay on the SD card."""
import logging
import os
import stat
import time

import pytest

from octoprint_piconsole import scripts

PASSWORD = "s3cret pässword"


class PasswordSudo(object):
    mode = "password"
    password = PASSWORD


def _start(tmp, content):
    runner = scripts.ScriptRunner(str(tmp), logging.getLogger("test"))
    return runner.start("job", "Job", content, "admin", PasswordSudo())


def _wait(job):
    deadline = time.time() + 10
    while job.running and time.time() < deadline:
        time.sleep(0.02)
    assert not job.running
    return job.read()[0].decode("utf-8")


def _contains_password(folder):
    return any(PASSWORD.encode("utf-8") in path.read_bytes() for path in folder.rglob("*") if path.is_file())


@pytest.fixture
def no_capabilities(monkeypatch):
    if not hasattr(os, "memfd_create"):
        pytest.skip("needs Python 3.8")
    monkeypatch.setattr(scripts, "_has_capabilities", lambda: False)


def test_password_is_readable_by_askpass_but_not_on_disk(tmp_path, no_capabilities):
    # twice, sudo runs the helper once per call
    job = _start(tmp_path, '"$SUDO_ASKPASS"; "$SUDO_ASKPASS"; sleep 1')
    path = job._password.path
    assert not _contains_password(tmp_path)
    assert _wait(job).startswith((PASSWORD + "\n") * 2)
    assert not os.path.exists(path)


def test_fallback_file_is_private_and_deleted(tmp_path, monkeypatch):
    monkeypatch.setattr(scripts, "_has_capabilities", lambda: True)
    job = _start(tmp_path, '"$SUDO_ASKPASS"; sleep 1')
    path = job._password.path
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert _wait(job).startswith(PASSWORD + "\n")
    assert not _contains_password(tmp_path)


def test_password_is_dropped_when_the_script_cannot_start(tmp_path, monkeypatch):
    created = []

    class Recorder(scripts.PasswordFile):
        def __init__(self, *args):
            super(Recorder, self).__init__(*args)
            created.append(self.path)

    def fail(*args, **kwargs):
        raise OSError("no memory")

    monkeypatch.setattr(scripts, "PasswordFile", Recorder)
    monkeypatch.setattr(scripts.subprocess, "Popen", fail)
    with pytest.raises(OSError):
        _start(tmp_path, "true")
    assert created and not os.path.exists(created[0])


def test_leftovers_are_deleted_on_startup(tmp_path):
    (tmp_path / "pw-old").write_text(PASSWORD)
    scripts.ScriptRunner(str(tmp_path), logging.getLogger("test"))
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "script_id, ok",
    [("abc", True), ("a-b_1", True), ("abc\n", False), ("../abc", False), ("-abc", False), ("", False), ("a" * 65, False)],
)
def test_valid_id(script_id, ok):
    assert scripts.valid_id(script_id) is ok
