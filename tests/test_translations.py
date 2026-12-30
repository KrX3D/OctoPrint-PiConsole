# coding=utf-8
"""The catalogs cover every text of the UI, and a translation can't break the page or a rollback."""
import gettext as gettext_module
import io
import os
import re

import pytest

from babel.messages.extract import extract_from_dir
from babel.messages.pofile import read_po

from conftest import DEFAULT_SCRIPTS, PACKAGE_DIR
from octoprint_piconsole import i18n, scripts, ssh

LANGUAGES = ["de", "en"]
SOURCES = [("**.py", "python"), ("static/js/**.js", "javascript"), ("templates/**.jinja2", "jinja2.ext:babel_extract")]
PLACEHOLDER = re.compile(r"%\(\w+\)s")


def _file(language, extension):
    return os.path.join(PACKAGE_DIR, "translations", language, "LC_MESSAGES", "messages." + extension)


def _catalog(language):
    with io.open(_file(language, "po"), "rb") as f:
        return dict((message.id, message.string) for message in read_po(f) if message.id)


def _builtin_scripts():
    for name in sorted(os.listdir(DEFAULT_SCRIPTS)):
        with io.open(os.path.join(DEFAULT_SCRIPTS, name), encoding="utf-8") as f:
            yield scripts.parse_meta(f.read())


def _used():
    used = set(entry[2] for entry in extract_from_dir(PACKAGE_DIR, SOURCES))
    for meta in _builtin_scripts():
        used.update([meta["name"], meta["description"]])
    return used


@pytest.mark.parametrize("language", LANGUAGES)
def test_catalog_matches_the_source(language):
    catalog = _catalog(language)
    used = _used()
    assert len(used) > 100  # the extraction found something
    assert sorted(used - set(catalog)) == [], "missing"
    assert sorted(set(catalog) - used) == [], "not used anymore"
    assert [msgid for msgid, text in catalog.items() if not text] == []


@pytest.mark.parametrize("language", LANGUAGES)
def test_compiled_catalog_is_up_to_date(language):
    """OctoPrint reads the .po for JavaScript, but the .mo for templates and server messages."""
    with io.open(_file(language, "mo"), "rb") as f:
        compiled = gettext_module.GNUTranslations(f)
    catalog = _catalog(language)
    assert dict((msgid, compiled.gettext(msgid)) for msgid in catalog) == catalog


@pytest.mark.parametrize("language", LANGUAGES)
def test_placeholders_are_kept(language):
    for msgid, text in _catalog(language).items():
        assert sorted(PLACEHOLDER.findall(text)) == sorted(PLACEHOLDER.findall(msgid)), msgid
        assert "%" not in PLACEHOLDER.sub("", text), msgid


@pytest.mark.parametrize("language", LANGUAGES)
def test_texts_are_safe_where_they_are_inserted(language):
    """Some texts end up in '...' strings inside data-bind attributes, others in dialog HTML."""
    catalog = _catalog(language)
    inside_js = set()
    for name in os.listdir(os.path.join(PACKAGE_DIR, "templates")):
        with io.open(os.path.join(PACKAGE_DIR, "templates", name), encoding="utf-8") as f:
            inside_js.update(re.findall(r"'\{\{ _\('([^']+)'\) \}\}'", f.read()))
    assert inside_js
    for msgid in inside_js:
        assert not set("'\\\n") & set(catalog[msgid]), msgid
    for msgid, text in catalog.items():
        assert "<" not in text, msgid


def test_broken_translation_falls_back_to_english(monkeypatch):
    def broken(message, **variables):
        raise KeyError("detial")

    monkeypatch.setattr(i18n, "_translate", broken)
    # must stay an SshError, a change to the sshd config is only rolled back on that
    with pytest.raises(ssh.SshError, match="Reloading SSH failed: exit code 1"):
        ssh._check((1, "", ""), i18n.gettext("Reloading SSH"))


def test_localize_script(monkeypatch):
    catalog = {"System info": "Systeminfo", "": "catalog header"}
    monkeypatch.setattr(i18n, "_translate", lambda message: catalog.get(message, message))
    script = dict(id="system_info", name="System info", description="", builtin=True)

    assert i18n.localize_script(script) == dict(script, name="Systeminfo")
    assert i18n.localize_script(dict(script, name="Mine"))["name"] == "Mine"
    assert i18n.localize_script(dict(script, builtin=False))["name"] == "System info"
    assert i18n.localize_script(None) is None
