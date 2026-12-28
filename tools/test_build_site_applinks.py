"""The two files that let a tapped course link open the app (Android App Links, iOS universal links)."""
import json
import tempfile
from pathlib import Path

import pytest

import build_site


def build(monkeypatch, team: str, sha: list) -> dict:
    monkeypatch.setattr(build_site, "APPLE_TEAM_ID", team)
    monkeypatch.setattr(build_site, "PLAY_SIGNING_SHA256", sha)
    with tempfile.TemporaryDirectory() as tmp:
        build_site.write_app_links(Path(tmp))
        return {p.name: json.loads(p.read_text(encoding="utf-8")) for p in Path(tmp).glob(".well-known/*")}


def test_both_files_name_the_app(monkeypatch):
    files = build(monkeypatch, "ABCDE12345", ["AA:BB"])
    target = files["assetlinks.json"][0]["target"]
    assert target == {"namespace": "android_app", "package_name": "com.yaaddi.app", "sha256_cert_fingerprints": ["AA:BB"]}
    details = files["apple-app-site-association"]["applinks"]["details"][0]
    assert details == {"appIDs": ["ABCDE12345.com.yaaddi.app"], "components": [{"/": "/courses/*"}]}


@pytest.mark.parametrize("team, sha, expected", [("", [], []), ("", ["AA"], ["assetlinks.json"]), ("T", [], ["apple-app-site-association"])])
def test_a_file_without_its_id_is_not_published(monkeypatch, team, sha, expected):
    assert sorted(build(monkeypatch, team, sha)) == expected


def test_the_real_ids_are_well_formed():
    assert len(build_site.APPLE_TEAM_ID) == 10
    assert build_site.PLAY_SIGNING_SHA256
    assert all(len(f.split(":")) == 32 for f in build_site.PLAY_SIGNING_SHA256)
