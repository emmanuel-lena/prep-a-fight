import pytest

from paf.simc_install import latest_build, parse_nightly_index

INDEX = """
<a href="simc-1210-01-macos-4c7c736.dmg">x</a>
<a href="simc-1210.01.4c7c736-win64.7z">x</a>
<a href="simc-1210.01.4c7c736-winarm64.7z">x</a>
<a href="simc-1205.01.ac79c0f-win64.7z">x</a>
"""


def test_parse_keeps_windows_builds_in_order():
    builds = parse_nightly_index(INDEX)
    assert [b.filename for b in builds] == [
        "simc-1210.01.4c7c736-win64.7z",
        "simc-1210.01.4c7c736-winarm64.7z",
        "simc-1205.01.ac79c0f-win64.7z",
    ]


def test_latest_build_per_arch():
    builds = parse_nightly_index(INDEX)
    b = latest_build(builds, "win64")
    assert b.version == "1210.01.4c7c736"
    assert b.url.endswith("/nightly/simc-1210.01.4c7c736-win64.7z")
    assert latest_build(builds, "winarm64").arch == "winarm64"


def test_latest_build_missing_arch():
    with pytest.raises(LookupError):
        latest_build(parse_nightly_index(""), "win64")


def test_a_new_game_version_is_taken_at_once_the_same_one_after_a_week():
    from paf.simc_install import UPDATE_AFTER, newer_build
    builds = parse_nightly_index(INDEX)
    assert newer_build("1210.01.4c7c736", 10 * UPDATE_AFTER, builds, "win64") is None  # already the latest
    assert newer_build("1205.01.ac79c0f", 0.0, builds, "win64").version == "1210.01.4c7c736"  # every class changed
    assert newer_build("1210.01.0ld0ld0", UPDATE_AFTER / 2, builds, "win64") is None
    assert newer_build("1210.01.0ld0ld0", UPDATE_AFTER, builds, "win64").version == "1210.01.4c7c736"


def _installed(tmp_path, monkeypatch, version="1205.01.ac79c0f"):
    from paf import simc_install
    monkeypatch.setattr(simc_install, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(simc_install.sys, "platform", "win32")
    monkeypatch.setattr(simc_install.shutil, "which", lambda name: None)  # not this computer's
    monkeypatch.setattr(simc_install, "windows_arch", lambda: "win64")
    monkeypatch.setattr(simc_install, "_get", lambda url: INDEX.encode())
    monkeypatch.delenv("PAF_SIMC", raising=False)
    exe = tmp_path / "simc" / version / "simc.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"old")
    return simc_install


def test_an_old_simc_is_replaced_only_once_nothing_runs(tmp_path, monkeypatch):
    import sys
    import types
    si = _installed(tmp_path, monkeypatch)
    asked = []

    class Archive:
        def __init__(self, *a):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extractall(self, folder):
            (folder / "simc.exe").write_bytes(b"new")

    def ready():
        asked.append(si.find_simc().read_bytes())  # the prep that runs still has its own
        return len(asked) == 3
    monkeypatch.setitem(sys.modules, "py7zr", types.SimpleNamespace(SevenZipFile=Archive))
    monkeypatch.setattr(si, "_download", lambda url, dest: dest.write_bytes(b""))
    monkeypatch.setattr(si, "READY_EVERY", 0.0)
    assert si.update_simc(ready) and asked == [b"old"] * 3
    assert si.find_simc().read_bytes() == b"new" and si.installed_nightly()[0] == "1210.01.4c7c736"
    assert not si.update_simc(ready) and len(asked) == 3  # up to date: nothing downloaded


def test_the_player_s_own_simc_and_a_download_in_progress_are_left_alone(tmp_path, monkeypatch):
    si = _installed(tmp_path, monkeypatch)
    monkeypatch.setattr(si, "install_nightly", lambda **k: pytest.fail("must not install"))
    (tmp_path / "simc" / ".installing").write_text("1", encoding="utf-8")
    assert not si.update_simc()
    (tmp_path / "simc" / ".installing").unlink()
    own = tmp_path / "own" / "simc.exe"
    own.parent.mkdir()
    own.write_bytes(b"mine")
    monkeypatch.setenv("PAF_SIMC", str(own))
    assert si.installed_nightly() is None and not si.update_simc()
