# coding=utf-8
"""Which requests need a recent login and which refuse API keys.

The plugin class needs OctoPrint, so the routes are checked in the source.
"""
import ast
import io
import os

import pytest

from conftest import PACKAGE_DIR
from octoprint_piconsole import auth

NEED_RECENT_LOGIN = {
    "terminal_open",
    "script_save",
    "script_delete",
    "script_run",
    "defaults_restore",
    "ssh_service",
    "ssh_password",
    "ssh_access",
}
# a running terminal must keep working, but not for an API key
NEED_LOGIN = {"terminal_read", "terminal_write", "terminal_resize", "terminal_close", "ssh_overview"}
PERMISSION_ONLY = {"scripts_list", "script_get", "jobs_list", "job_get", "job_kill"}


def _routes():
    with io.open(os.path.join(PACKAGE_DIR, "__init__.py"), encoding="utf-8") as f:
        tree = ast.parse(f.read())
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and any(
            isinstance(d, ast.Call) and getattr(d.func, "attr", "") == "route" for d in node.decorator_list
        ):
            yield node


def _protection(function):
    """The check has to be the first statement, before anything is read or done."""
    call = function.body[0].value
    recent = any(k.arg == "recent" and k.value.value is True for k in call.keywords)
    return call.func.attr, recent


def test_every_route_has_the_right_protection():
    found = dict((route.name, _protection(route)) for route in _routes())
    expected = dict((name, ("_require_login", True)) for name in NEED_RECENT_LOGIN)
    expected.update((name, ("_require_login", False)) for name in NEED_LOGIN)
    expected.update((name, ("_require", False)) for name in PERMISSION_ONLY)
    assert found == expected


@pytest.mark.parametrize(
    "mechanism, need_recent, recent, reason",
    [
        ("password", True, True, None),
        ("password", True, False, "reauthenticate"),
        ("remember_me", True, False, "reauthenticate"),
        ("password", False, False, None),
        # OctoPrint reports API keys as recently checked
        ("apikey", True, True, "api_key"),
        ("apikey", False, True, "api_key"),
        (None, True, True, None),
    ],
)
def test_refusal(mechanism, need_recent, recent, reason):
    result = auth.refusal(mechanism, need_recent, lambda: recent)
    assert (result[1] if result else None) == reason
