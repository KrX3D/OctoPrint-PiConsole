# coding=utf-8
"""Translated server messages, in the language of the browser that sent the request."""
from __future__ import absolute_import

try:
    from flask_babel import gettext as _translate
except ImportError:  # the tests run without OctoPrint

    def _translate(message, **variables):
        return message % variables if variables else message


def gettext(message, **variables):
    """Never raises: ssh.py only rolls back a bad sshd config on ``SshError``, so a broken
    translation (e.g. an uploaded language pack) must not replace that error with another one."""
    try:
        return _translate(message, **variables)
    except Exception:
        return message % variables if variables else message


def localize_script(script):
    """Translates name and description of a built-in script. Edited texts are not in the catalog and stay."""
    if script is None or not script["builtin"]:
        return script
    # an empty msgid would return the catalog header
    return dict(script, **{key: gettext(script[key]) for key in ("name", "description") if script[key]})
