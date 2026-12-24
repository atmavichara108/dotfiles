#!/usr/bin/env python3
"""Тесты операции «ОМ» (om-*): изолированные HOME/состояние, без сети и X.

Проверяют: om-theme (генерация слоёв), om-cheatsheet (парсинг keys.py),
om-snapshot (create/list/restore), om-webapp (desktop-файл), om-osd --dry-run,
om-idle selftest, om-updates parse, om-menu --print.
"""
import json
import os
import runpy
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BIN = REPO / "om/.local/bin"
PY = sys.executable


def run(cmd, env=None, timeout=60):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)


def _env(tmp_path, **extra):
    env = dict(os.environ)
    env.update({
        "HOME": str(tmp_path),
        "OM_CONFIG_DIR": str(tmp_path / ".config/om"),
        "OM_STATE_DIR": str(tmp_path / ".local/state/om"),
        "OM_CACHE_DIR": str(tmp_path / ".cache/om"),
        "OM_WAL_CACHE": str(tmp_path / ".cache/wal"),
        "OM_BTOP_THEMES": str(tmp_path / ".config/btop/themes"),
        "OM_BAT_THEMES": str(tmp_path / ".config/bat/themes"),
        "OM_THEME_NO_RELOAD": "1",
    })
    env.update(extra)
    return env


def _wal_fixture(tmp_path):
    wal = tmp_path / ".cache/wal"
    wal.mkdir(parents=True, exist_ok=True)
    (wal / "colors.json").write_text(json.dumps({
        "wallpaper": "/tmp/w.png", "special": {"background": "#101010", "foreground": "#eeeeee"},
        "colors": {f"color{i}": f"#0000{i:02x}" for i in range(16)}}), encoding="utf-8")
    (wal / "colors-alacritty.toml").write_text('[colors.primary]\nbackground = "#101010"\n', encoding="utf-8")
    (wal / "btopwal.theme").write_text('theme[main_bg]="#101010"\n', encoding="utf-8")


def test_om_theme_apply_generates_layers(tmp_path):
    _wal_fixture(tmp_path)
    env = _env(tmp_path, OM_WALLPAPERS=str(tmp_path / "wallpapers"))
    r = run([PY, str(BIN / "om-theme"), "apply", "--quiet"], env=env)
    assert r.returncode == 0, r.stderr
    cfg = tmp_path / ".config/om"
    for f in ("rofi-colors.rasi", "alacritty-colors.toml", "gtk-colors.css",
              "nvim-theme.lua", "tmux-colors.conf"):
        assert (cfg / f).exists(), f
    assert (tmp_path / ".config/btop/themes/wal.theme").exists()
    assert "nvim_set_hl" in (cfg / "nvim-theme.lua").read_text(encoding="utf-8")
    assert "@define-color background #101010;" in (cfg / "gtk-colors.css").read_text(encoding="utf-8")
    st = json.loads((tmp_path / ".local/state/om/theme.json").read_text(encoding="utf-8"))
    assert st["palette"]["background"] == "#101010"


def test_om_cheatsheet_parses_keys(tmp_path):
    env = _env(tmp_path, OM_KEYS_PY=str(REPO / "qtile/.config/qtile/keys.py"))
    r = run([PY, str(BIN / "om-cheatsheet"), "--print"], env=env)
    assert r.returncode == 0
    out = r.stdout
    assert "Super+Return — Terminal" in out
    assert len(out.splitlines()) > 50
    assert (tmp_path / ".cache/om/cheatsheet.md").exists()


def test_om_snapshot_create_list_restore(tmp_path):
    env = _env(tmp_path)
    r = run([PY, str(BIN / "om-snapshot"), "create", "--tag", "t1"], env=env, timeout=90)
    assert r.returncode == 0, r.stderr
    sid = json.loads(r.stdout)["id"]
    r = run([PY, str(BIN / "om-snapshot"), "list", "--json"], env=env)
    snaps = json.loads(r.stdout)
    assert snaps and snaps[0]["id"] == sid
    dest = tmp_path / "restore-here"
    r = run([PY, str(BIN / "om-snapshot"), "restore", sid, "--to", str(dest)], env=env)
    assert r.returncode == 0, r.stderr
    assert dest.is_dir()


def test_om_webapp_add_list_remove(tmp_path):
    env = _env(tmp_path, OM_WEBAPP_DIR=str(tmp_path / "apps"))
    r = run([PY, str(BIN / "om-webapp"), "https://example.com/x", "--name", "Икс"], env=env)
    assert r.returncode == 0, r.stderr
    fp = Path(r.stdout.strip())
    assert fp.exists()
    txt = fp.read_text(encoding="utf-8")
    assert "chromium-happ --app=https://example.com/x" in txt
    r = run([PY, str(BIN / "om-webapp"), "--list"], env=env)
    assert "example.com-x" in r.stdout and "Икс" in r.stdout
    r = run([PY, str(BIN / "om-webapp"), "--remove", "example.com-x"], env=env)
    assert r.returncode == 0 and not fp.exists()


def test_om_osd_and_idle_and_menu(tmp_path):
    env = _env(tmp_path)
    r = run([PY, str(BIN / "om-osd"), "--dry-run", "volume", "up"], env=env)
    assert r.returncode == 0 and "Громкость" in r.stdout
    r = run([PY, str(BIN / "om-idle"), "selftest"], env=env)
    assert r.returncode == 0 and "PASS" in r.stdout
    r = run([PY, str(BIN / "om-menu"), "--print"], env=env)
    assert r.returncode == 0 and "om" not in r.stderr
    assert "Тема" in r.stdout and "Агент" in r.stdout


def test_om_idle_new_timings_and_cheatsheet_actions(tmp_path):
    env = _env(tmp_path, OM_KEYS_PY=str(REPO / "qtile/.config/qtile/keys.py"))
    import importlib.machinery, importlib.util
    loader = importlib.machinery.SourceFileLoader("om_idle_t", str(BIN / "om-idle"))
    spec = importlib.util.spec_from_loader("om_idle_t", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    assert mod.DEFAULTS["dim_sec"] == 1800
    assert mod.DEFAULTS["lock_sec"] == 10800
    acts, st = mod.step(1900, mod.DEFAULTS, {}, None)
    assert acts == ["dim"] and st.get("dim") is True
    acts, st = mod.step(10900, mod.DEFAULTS, st, None)
    assert acts == ["lock"]
    r = run([PY, str(BIN / "om-cheatsheet"), "--list-actions"], env=env)
    assert r.returncode == 0
    assert "HD ОМ" in r.stdout or "OSD" in r.stdout
    assert "тема" in r.stdout.lower() and "OSD" in r.stdout

def test_om_updates_parse():
    mod = runpy.run_path(str(BIN / "om-updates"))
    rows = mod["parse"]("aether 4.30.0-1 -> 5.1.0-1\nargagg 0.4.7-3 -> 0.4.7-6 [31d5h]\nnot a line\n")
    assert len(rows) == 2
    assert rows[0]["name"] == "aether" and rows[0]["new"] == "5.1.0-1"
