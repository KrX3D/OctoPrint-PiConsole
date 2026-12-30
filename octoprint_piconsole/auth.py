# coding=utf-8
from __future__ import absolute_import

from .i18n import gettext

try:
    from octoprint.server.util.flask import credentials_checked_recently
except ImportError:  # OctoPrint before 1.10 has no reauthentication

    def credentials_checked_recently():
        return True


API_KEY = "apikey"  # octoprint.server.util.LoginMechanism.APIKEY


def refusal(login_mechanism, need_recent_login, checked_recently=credentials_checked_recently):
    """Why a request with the right permission is still refused: ``(message, reason)`` or ``None``.

    A shell is worth more than the rest of the API, so an API key is never enough for it.
    OctoPrint counts API keys as recently checked, so they need their own check.
    """
    if login_mechanism == API_KEY:
        return gettext("This is not available with an API key, log in with your password"), "api_key"
    if need_recent_login and not checked_recently():
        return gettext("Please enter your OctoPrint password again"), "reauthenticate"
    return None
