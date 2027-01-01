"""Characterize catalog and workspace resolution at the source-field boundary."""

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from backend.config_fields import Field
from backend.jsonc import Document, LayoutConfigError
from backend.layout_config import resolve_workspaces
from backend.pane_catalog import Catalog


def catalog(root, **recipe):
    source = {"pane_templates": {"tool": {"executable": sys.executable, **recipe}}}
    document = Document(root / "catalog.jsonc", json.dumps(source))
    return Catalog(document, root, {"PATH": "fallback"}, is_default=False, stock_document=None)


def resolve(book, spaces, *, offline=False):
    document = Document(book.root / "layout.jsonc", json.dumps({"workspaces": spaces}))
    return resolve_workspaces(Field(document, document.root).at("workspaces"), book, book.bindings, offline=offline)


def test_shell_search_order_and_optional_fields(tmp_path):
    options = {"shellType": "custom", "startupCommand": "", "configuredShell": False,
               "configurable": True, "elevated": False, "other": True, "readyTimeout": 4, "label": "Editor"}
    book = catalog(tmp_path, executable={"findOnPath": ["missing", "editor"]}, role="shell",
                   pathPrepend=["bin"], env={"Path": "local"}, args=["${name}"], **options)
    with patch("backend.pane_catalog.shutil.which", side_effect=[None, sys.executable]) as which:
        pane = book.resolve("tool", "Edit")
    search = os.pathsep.join([str(tmp_path / "bin"), "local"])
    assert [call.args for call in which.call_args_list] == [("missing",), ("editor",)]
    assert [call.kwargs for call in which.call_args_list] == [{"path": search}] * 2
    assert pane == {
        "id": "Edit", "title": "Edit", "template": "tool", "kind": "shell", "role": "shell",
        "command": [str(Path(sys.executable).resolve()), "Edit"], "cwd": str(tmp_path.parent),
        "autoStart": True, "ptyBridge": False, "env": {"Path": "local"}, "pathPrepend": [str(tmp_path / "bin")],
        **options,
    }


def test_wrapper_fallback_applies_to_requirement_and_provider(tmp_path):
    wrapper = tmp_path / "scripts/wrapper.py"
    client = tmp_path / "aichat/wrappers/managed.py"
    for path in (wrapper, client):
        path.parent.mkdir(parents=True)
        path.touch()
    old = str(tmp_path / "wrapper.py")
    book = catalog(tmp_path, args=[old, "antigravity"], requires=[old], ptyBridge=True, managedAgent="agy")
    pane = book.resolve("tool", "Agent")
    assert pane["command"][1:] == [str(wrapper), "antigravity"]
    assert (pane["managedAgent"], pane["mode"], pane["verbosity"]) == ("agy", "stream", "verbose")
    with pytest.raises(LayoutConfigError, match="managedAgent: Agent panes require"):
        book.resolve("tool", "Agent", overrides={"elevated": True})


def test_offline_skips_missing_paths_but_still_searches_bare_executables(tmp_path):
    entry = [{"workspace": "Space", "panes": ["tool"]}]
    book = catalog(tmp_path, executable="./missing.exe", requires=["absent"])
    with pytest.raises(LayoutConfigError, match=r"requires.0: required path does not exist"):
        resolve(book, entry)
    panes, *_ = resolve(book, entry, offline=True)
    assert panes[0]["command"] == [str(tmp_path / "missing.exe")]
    book = catalog(tmp_path, executable={"findOnPath": ["none", "other"]})
    with patch("backend.pane_catalog.shutil.which", return_value=None) as find, pytest.raises(LayoutConfigError) as err:
        resolve(book, entry, offline=True)
    assert err.value.message == "pane_templates.tool.executable: executable not found: none, other"
    find.assert_called_with("other", path="fallback")


def test_group_sources_hosts_and_forward_dependencies(tmp_path):
    group = {"template": "tool", "names": ["one", "two"], "job_title": "Pilot",
             "readyAfter": ["Leader", "lead", "Leader"]}
    leader = {"template": "tool", "name": "Leader", "id": "lead"}
    options = {"sidePane": "builder", "sideWidth": 30, "layoutStyle": "rows",
               "minColumnWidthPx": 100, "minRowHeightPx": 80}
    panes, spaces, sources, instructions = resolve(catalog(tmp_path), [
        {"workspace": "Crew", "id": "a", "type": "chrome", "panes": [group], "maximized": "two", **options},
        {"workspace": "Site", "id": "b", "type": "webview2", "url": "http://127.0.0.1", "port": 8080},
        {"workspace": "Lead", "id": "c", "panes": [leader]},
    ])
    assert [pane["id"] for pane in panes] == ["one", "two", "lead"]
    assert [pane.get("readyAfter") for pane in panes] == [["lead"], ["lead"], None]
    assert [pane.get("job_title") for pane in panes] == ["Pilot", "Pilot", None]
    assert sources == {"one": (group, 0), "two": (group, 1), "lead": (leader, 0)}
    assert instructions["two"].trail == ("workspaces", 0, "panes", 0, "job_title")
    assert instructions["lead"].trail == ("workspaces", 2, "panes", 0, "template")
    assert spaces[0] == {"id": "a", "name": "Crew", "host": "chrome", "maximized": "two", **options,
                         "layout": {"one": {"x": 0, "y": 0, "w": 6, "h": 12},
                                    "two": {"x": 6, "y": 0, "w": 6, "h": 12}}}
    assert spaces[1] == {"id": "b", "name": "Site", "host": "webview2", "type": "web",
                         "url": "http://127.0.0.1:8080", "layout": {}, "maximized": None}


@pytest.mark.parametrize(("fields", "message"), [
    ({"url": "x", "port": None}, "url: a URL requires type web, chrome or webview2"),
    ({"type": "web", "url": "https://example.org", "port": None}, "url: port cannot be null"),
    ({"type": "chrome", "port": 42}, "port: a workspace port requires a URL"),
    ({"type": "web", "url": "https://example.org", "panes": ["tool"], "layout": {"a": 1}},
     "panes: a web workspace cannot contain terminal panes"),
    ({"panes": ["tool", "tool"]}, "panes.1: duplicate pane name or ID: 'tool'"),
    ({"panes": [], "maximized": "other"}, "maximized: maximized must reference a pane ID in this workspace"),
    ({"panes": [{"template": "tool", "name": "a", "readyAfter": "absent"}]},
     "panes.0.readyAfter: readyAfter references an unknown pane"),
    ({"panes": [{"template": "tool", "name": "a", "readyAfter": "a"}]},
     "panes.0.readyAfter: circular readyAfter dependency"),
])
def test_workspace_error_source_and_precedence(tmp_path, fields, message):
    with pytest.raises(LayoutConfigError) as error:
        resolve(catalog(tmp_path), [{"workspace": "Tools", **fields}])
    assert error.value.path == tmp_path / "layout.jsonc"
    assert error.value.message == "workspaces.0." + message


def test_workspace_setup_records_paths_without_creating_them(tmp_path):
    root = tmp_path / "app"
    root.mkdir()
    book = catalog(root, paneWorkspace=True, cwd="../Temp/${name}")
    workspace = tmp_path / "Temp/Agent"
    with pytest.raises(LayoutConfigError) as err:
        book.resolve("tool", "Agent")
    assert err.value.message == f"pane_templates.tool.cwd: working directory does not exist: {workspace}"
    setup = []
    pane = book.resolve_pane("tool", "Agent", {}, None, book.location, setup)
    assert pane["cwd"] == str(workspace)
    (paths, source), = setup
    assert paths == (workspace.parent, workspace, workspace.parent / "Scratch", workspace.parent / "Scratch/Agent")
    assert source.trail == ("pane_templates", "tool", "cwd")
    assert not workspace.parent.exists()


def test_required_services_keep_first_occurrence_order(tmp_path):
    service = {"check": {"type": "httpJson", "url": "http://127.0.0.1", "expect": {"ok": True}},
               "timeoutSeconds": 5, "intervalSeconds": 1}
    source = {"services": {"a": service, "b": service},
              "pane_templates": {"tool": {"executable": sys.executable, "requiresServices": ["b", "a", "b"]}}}
    document = Document(tmp_path / "catalog.jsonc", json.dumps(source))
    book = Catalog(document, tmp_path, {}, is_default=False, stock_document=None)
    assert book.resolve("tool", "Pane")["requiresServices"] == [service | {"name": key} for key in ("b", "a")]


@pytest.mark.parametrize(("name", "reason"), [
    ("P0", "duplicate pane name or ID: 'P0'"),
    ("more", "a layout can contain at most 32 panes"),
])
def test_global_pane_limit_checks_duplicate_first(tmp_path, name, reason):
    group = {"template": "tool", "names": [f"p{i}" for i in range(32)]}
    with pytest.raises(LayoutConfigError) as err:
        resolve(catalog(tmp_path), [{"workspace": "Group", "panes": [group]},
                                    {"workspace": "Other", "panes": [{"name": name, "template": "tool"}]}])
    assert err.value.message == "workspaces.1.panes.0.name: " + reason
