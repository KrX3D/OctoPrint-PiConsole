# coding=utf-8
from __future__ import absolute_import

import getpass
import os
import pwd
import re
import signal

from .i18n import gettext
from .sudo import run

SSHD = "/usr/sbin/sshd"
SSH_KEYGEN = "/usr/bin/ssh-keygen"
SSHD_CONFIG = "/etc/ssh/sshd_config"
DROPIN_DIR = "/etc/ssh/sshd_config.d"
DROPIN = DROPIN_DIR + "/piconsole.conf"
SERVICE = "ssh.service"
SOCKET = "ssh.socket"
INCLUDE_LINE = re.compile(r"^\s*Include\s+/etc/ssh/sshd_config\.d/\*\.conf\s*$", re.IGNORECASE | re.MULTILINE)
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128


class SshError(Exception):
    pass


def _crash_signal(rc):
    """Signal name if a process was killed by a signal (directly or reported by sudo), else None."""
    number = -rc if rc < 0 else rc - 128 if rc > 128 else None
    # 255 is a plain error exit (sshd -t with a bad config), not signal 127
    if number is None or not 1 <= number <= 64:
        return None
    try:
        return signal.Signals(number).name
    except ValueError:
        return "signal {}".format(number)


def _check(result, what):
    rc, out, err = result
    if rc != 0:
        crash = _crash_signal(rc)
        detail = err or out
        if not detail:
            detail = gettext("crashed with %(signal)s", signal=crash) if crash else gettext("exit code %(code)s", code=rc)
        raise SshError(gettext("%(action)s failed: %(detail)s", action=what, detail=detail))
    return out


def check_sshd(sudo):
    rc, out, err = sudo.run([SSHD, "-t"])
    if rc == 0:
        return
    crash = _crash_signal(rc)
    if crash:
        raise SshError(
            gettext(
                "sshd crashes (%(signal)s) - its program files or libraries are damaged, usually by a failing SD card. "
                "Run the 'Enable SSH' script, it reinstalls them, and 'Check system files' to see what else is damaged.",
                signal=crash,
            )
        )
    raise SshError(gettext("The sshd configuration is invalid: %(detail)s", detail=err or out))


def _read_file(path, sudo):
    try:
        with open(path) as f:
            return f.read()
    except IOError as e:
        if getattr(e, "errno", None) == 2:  # ENOENT
            return None
    if not sudo.available:
        return None
    rc, out, _ = sudo.run(["cat", path])
    return out if rc == 0 else None


def include_supported(sudo):
    """Only sshd configs that include sshd_config.d/*.conf can be managed (Debian 11+)."""
    config = _read_file(SSHD_CONFIG, sudo)
    return bool(config) and INCLUDE_LINE.search(config) is not None


def denied_users(sudo):
    text = _read_file(DROPIN, sudo) or ""
    denied = []
    for line in text.splitlines():
        parts = line.split()
        if parts and parts[0].lower() == "denyusers":
            denied.extend(parts[1:])
    return denied


def login_users():
    users = []
    for entry in pwd.getpwall():
        if not 1000 <= entry.pw_uid < 65534:
            continue
        if not entry.pw_shell or entry.pw_shell.endswith(("nologin", "false")):
            continue
        users.append(entry)
    return sorted(users, key=lambda e: e.pw_name)


def _password_state(name, sudo):
    if not sudo.available:
        return None
    rc, out, _ = sudo.run(["passwd", "-S", name], timeout=10)
    if rc != 0 or not out:
        return None
    parts = out.split()
    return parts[1] if len(parts) > 1 else None  # P = set, L = locked, NP = none


def _unit_state(command, unit):
    return run(["systemctl", command, unit], timeout=10)[1] or "unknown"


def service_status():
    status = dict(
        installed=os.path.exists(SSHD),
        enabled=_unit_state("is-enabled", SERVICE),
        active=_unit_state("is-active", SERVICE),
    )
    # newer Debian can start sshd on demand via ssh.socket
    socket_active = _unit_state("is-active", SOCKET) == "active"
    status["running"] = status["active"] == "active" or socket_active
    return status


def overview(sudo):
    denied = set(denied_users(sudo))
    me = getpass.getuser()
    users = [
        dict(
            name=entry.pw_name,
            uid=entry.pw_uid,
            home=entry.pw_dir,
            shell=entry.pw_shell,
            password=_password_state(entry.pw_name, sudo),
            ssh_allowed=entry.pw_name not in denied,
            octoprint_user=entry.pw_name == me,
        )
        for entry in login_users()
    ]
    rc, ips, _ = run(["hostname", "-I"], timeout=5)
    return dict(
        sudo_mode=sudo.mode,
        sudo_available=sudo.available,
        include_supported=include_supported(sudo),
        service=service_status(),
        users=users,
        ips=ips.split() if rc == 0 else [],
        dropin=DROPIN,
    )


def _require_user(name):
    if name not in [entry.pw_name for entry in login_users()]:
        raise SshError(gettext("%(name)s is not a login user", name=name))


def validate_password(password):
    if not isinstance(password, str):
        return gettext("Invalid password")
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        return gettext(
            "The password needs %(min)s to %(max)s characters", min=MIN_PASSWORD_LENGTH, max=MAX_PASSWORD_LENGTH
        )
    if any(c in password for c in "\r\n\0"):
        return gettext("The password must not contain line breaks")
    return None


def set_password(name, password, sudo):
    _require_user(name)
    error = validate_password(password)
    if error:
        raise SshError(error)
    # via stdin, so the password never shows up in a process list
    _check(sudo.run(["chpasswd"], input="{}:{}\n".format(name, password)), "chpasswd")


def _write_dropin(denied, sudo):
    if not denied:
        _check(sudo.run(["rm", "-f", DROPIN]), gettext("Removing %(path)s", path=DROPIN))
        return
    content = (
        "# Managed by OctoPrint-PiConsole: users blocked from SSH login\n"
        "DenyUsers {}\n".format(" ".join(sorted(denied)))
    )
    _check(sudo.run(["mkdir", "-p", DROPIN_DIR]), gettext("Creating %(path)s", path=DROPIN_DIR))
    # written next to it and moved into place, so a full disk can't leave an empty or half written
    # drop-in; sshd only includes *.conf and ignores the temporary name
    temporary = DROPIN + ".tmp"
    try:
        _check(sudo.run(["tee", temporary], input=content), gettext("Writing %(path)s", path=DROPIN))
        _check(sudo.run(["mv", "-f", temporary, DROPIN]), gettext("Writing %(path)s", path=DROPIN))
    except SshError:
        sudo.run(["rm", "-f", temporary])
        raise


def set_ssh_allowed(name, allowed, sudo):
    _require_user(name)
    if not include_supported(sudo):
        raise SshError(
            gettext(
                "%(path)s does not include sshd_config.d/*.conf, so users can't be blocked from here", path=SSHD_CONFIG
            )
        )

    before = set(denied_users(sudo))
    after = set(before)
    if allowed:
        after.discard(name)
    else:
        after.add(name)
    if after == before:
        return

    _write_dropin(after, sudo)
    try:
        check_sshd(sudo)
        if _unit_state("is-active", SERVICE) == "active":
            _check(sudo.run(["systemctl", "reload", SERVICE]), gettext("Reloading SSH"))
    except SshError as e:
        try:
            _write_dropin(before, sudo)
        except SshError as rollback:
            raise SshError(
                gettext(
                    "%(error)s - undoing the change failed too, check %(path)s: %(rollback)s",
                    error=e,
                    path=DROPIN,
                    rollback=rollback,
                )
            )
        raise


def set_service(enabled, sudo):
    if enabled:
        if not os.path.exists(SSHD):
            raise SshError(gettext("openssh-server is not installed - run the 'Enable SSH' script, it installs it"))
        # missing host keys are a common reason for sshd refusing to start on a Pi
        _check(sudo.run([SSH_KEYGEN, "-A"]), gettext("Creating host keys"))
        check_sshd(sudo)
        _check(sudo.run(["systemctl", "enable", SERVICE]), gettext("Enabling SSH"))
        _check(sudo.run(["systemctl", "restart", SERVICE]), gettext("Starting SSH"))
    else:
        if run(["systemctl", "cat", SOCKET], timeout=10)[0] == 0:
            _check(sudo.run(["systemctl", "disable", "--now", SOCKET]), gettext("Disabling ssh.socket"))
        _check(sudo.run(["systemctl", "disable", "--now", SERVICE]), gettext("Disabling SSH"))
