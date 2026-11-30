"""
tools/release_check.py: the check job's provenance rules (against a fake GitHub API), and the
manifest it writes (which must then sign and verify like any other).
"""
import copy
import hashlib
import importlib.util
import json
import os

import pytest

from conftest import ROOT

spec = importlib.util.spec_from_file_location("release_check", ROOT / "tools" / "release_check.py")
release_check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_check)

MAIN = "a" * 40
OLD = "b" * 40
RUN = 4242


RELEASE = [{"name": "release", "expired": False}]


class FakeApi:
    """Answers the calls check_provenance makes, from data the test can break.

    `recent` is the release workflow's successful push runs on main, NEWEST FIRST, as
    (run id, head sha, artifacts). By default it's just this run, with its release artifact.
    """

    def __init__(self, run, artifacts=None, recent=None):
        self.run = run
        artifacts = artifacts if artifacts is not None else RELEASE
        self.recent = recent if recent is not None else [(RUN, MAIN, artifacts)]
        self.artifacts = {rid: arts for rid, _, arts in self.recent}
        self.artifacts.setdefault(RUN, artifacts)

    def get_json(self, path):
        base = "/repos/PlonkWorks/PlonkWave/actions"
        if path == f"{base}/runs/{RUN}":
            return self.run
        if path == f"{base}/workflows/release.yml/runs?branch=main&event=push&status=success&per_page=30":
            return {"workflow_runs": [{"id": rid, "head_sha": sha} for rid, sha, _ in self.recent]}
        for rid, arts in self.artifacts.items():
            if path == f"{base}/runs/{rid}/artifacts":
                return {"artifacts": arts}
        raise AssertionError(f"unexpected API call {path}")


GOOD_RUN = {"repository": {"full_name": "PlonkWorks/PlonkWave"}, "path": ".github/workflows/release.yml",
            "event": "push", "head_branch": "main", "status": "completed", "conclusion": "success",
            "head_sha": MAIN, "display_title": "Merge pull request #9 from PlonkWorks/develop"}


def run_with(**changes):
    run = copy.deepcopy(GOOD_RUN)
    run.update(changes)
    return run


# --- provenance --------------------------------------------------------------------------------
def test_a_successful_release_build_of_main_as_it_is_now_passes():
    facts = release_check.check_provenance(FakeApi(GOOD_RUN), "PlonkWave", RUN)
    assert facts["head_sha"] == MAIN and facts["artifact"] == "release"


def test_the_workflow_path_may_carry_a_ref_suffix():
    run = run_with(path=".github/workflows/release.yml@refs/heads/main")
    assert release_check.check_provenance(FakeApi(run), "PlonkWave", RUN)["head_sha"] == MAIN


@pytest.mark.parametrize("change, why", [
    ({"repository": {"full_name": "PlonkWorks/Other"}}, "another repo"),
    ({"path": ".github/workflows/ci.yml"}, "not the release workflow"),
    ({"event": "pull_request"}, "not a push to main"),
    ({"event": "workflow_dispatch"}, "not a push to main"),
    ({"head_branch": "feat/evil"}, "not main"),
    ({"conclusion": "failure"}, "hasn't succeeded"),
    ({"status": "in_progress", "conclusion": None}, "hasn't succeeded"),
    ({"head_sha": OLD}, "the newest release build of main is run"),
])
def test_anything_else_is_refused_before_download(change, why):
    with pytest.raises(release_check.Refused, match=why):
        release_check.check_provenance(FakeApi(run_with(**change)), "PlonkWave", RUN)


def test_later_merges_that_built_nothing_dont_strand_a_waiting_release():
    # What happened to 1.0.1: two merges reached main after its build, without a VERSION bump,
    # so their runs uploaded no artifact. 1.0.1 is still the newest release build: signable.
    recent = [(RUN + 2, OLD, []), (RUN + 1, OLD, []), (RUN, MAIN, RELEASE)]
    assert release_check.check_provenance(FakeApi(GOOD_RUN, recent=recent), "PlonkWave", RUN)["head_sha"] == MAIN


def test_an_older_release_cant_be_signed_once_a_newer_release_is_built():
    recent = [(RUN + 1, OLD, RELEASE), (RUN, MAIN, RELEASE)]
    with pytest.raises(release_check.Refused, match="the newest release build of main is run"):
        release_check.check_provenance(FakeApi(GOOD_RUN, recent=recent), "PlonkWave", RUN)


def test_a_newer_release_still_counts_after_its_artifact_expired():
    # Expired files mustn't make an older release signable again.
    recent = [(RUN + 1, OLD, [{"name": "release", "expired": True}]), (RUN, MAIN, RELEASE)]
    with pytest.raises(release_check.Refused, match="the newest release build of main is run"):
        release_check.check_provenance(FakeApi(GOOD_RUN, recent=recent), "PlonkWave", RUN)


def test_a_run_too_far_back_or_not_a_release_is_refused():
    with pytest.raises(release_check.Refused, match="built a release"):
        release_check.check_provenance(FakeApi(GOOD_RUN, recent=[(RUN + 1, OLD, [])]), "PlonkWave", RUN)


def test_an_api_error_is_a_clear_refusal_not_a_traceback(monkeypatch):
    import urllib.error

    def forbidden(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, None)
    monkeypatch.setattr(release_check.urllib.request, "urlopen", forbidden)
    api = release_check.Api("a-token")
    with pytest.raises(release_check.Refused, match="answered 403"):
        api.get_json("/repos/PlonkWorks/PlonkWave/branches/main")
    # ...and through the command line it's exit 1 with that message, like any refusal.
    monkeypatch.setenv("GH_TOKEN", "a-token")
    assert release_check.main(["provenance", "--repo", "PlonkWave", "--run-id", "1"]) == 1


def test_the_outputs_go_to_github_output_without_tee(monkeypatch, tmp_path):
    out = tmp_path / "github_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    assert release_check.main(["provenance", "--repo", "PlonkWave", "--run-id", str(RUN)], api=FakeApi(GOOD_RUN)) == 0
    # app_key_secret is empty: PlonkWave's app carries no ESP-IDF signature, so the sign job gets no app key.
    assert out.read_text() == f"head_sha={MAIN}\nartifact=release\napp_key_secret=\n"


@pytest.mark.parametrize("artifacts, why", [
    # No release artifact at all: that run built nothing, so the newest-release walk refuses it.
    ([], "built a release"),
    ([{"name": "other", "expired": False}], "built a release"),
    # A release artifact, but not exactly one usable copy: the artifact check refuses it.
    ([{"name": "release", "expired": False}, {"name": "release", "expired": False}], "no single artifact"),
    ([{"name": "release", "expired": True}], "expired"),
])
def test_the_release_artifact_must_be_there_once_and_unexpired(artifacts, why):
    with pytest.raises(release_check.Refused, match=why):
        release_check.check_provenance(FakeApi(GOOD_RUN, artifacts=artifacts), "PlonkWave", RUN)


def test_a_repo_not_in_projects_json_is_refused():
    with pytest.raises(release_check.Refused, match="isn't in ci/projects.json"):
        release_check.check_provenance(FakeApi(GOOD_RUN), "SomethingElse", RUN)


def test_the_command_line_refuses_odd_repo_names():
    assert release_check.main(["provenance", "--repo", "../x", "--run-id", "1"], api=FakeApi(GOOD_RUN)) == 1


def test_the_command_line_prints_outputs_for_github(capsys):
    assert release_check.main(["provenance", "--repo", "PlonkWave", "--run-id", str(RUN)], api=FakeApi(GOOD_RUN)) == 0
    assert capsys.readouterr().out.splitlines() == [f"head_sha={MAIN}", "artifact=release", "app_key_secret="]


# --- the manifest ------------------------------------------------------------------------------
# The release names (plonkmanifest.image_file_names) for the build below.
FACTORY = "PlonkWave-factory-1.0.1.bin"
LAUNCHER = "PlonkWave-Launcher-1.0.1.bin"


@pytest.fixture
def build(tmp_path):
    """What PlonkWave's release workflow uploads."""
    images = tmp_path / "build"
    images.mkdir()
    (images / LAUNCHER).write_bytes(os.urandom(2048))
    (images / FACTORY).write_bytes(os.urandom(4096))
    (images / "build-info.json").write_text(json.dumps(
        {"project": "plonkwave", "version": "1.0.1", "commit": MAIN, "run_id": RUN, "notes": "First signed release."}))
    return images


def test_the_manifest_takes_chip_and_board_from_projects_json_and_records_the_source(build, tmp_path, tool):
    facts = release_check.write_manifest("PlonkWave", RUN, MAIN, build, tmp_path / "out")
    _, m = tool.load_manifest(tmp_path / "out" / "manifest.json")
    assert tool.problems_in(m) == []
    assert (m["project"], m["version"], m["chip"], m["board"]) == ("plonkwave", "1.0.1", "ESP32-S3", "m5stack-cores3")
    assert m["source"] == {"repo": "PlonkWorks/PlonkWave", "commit": MAIN, "run_id": RUN}
    assert m["notes"] == "First signed release."
    assert m["factory"]["sha256"] == hashlib.sha256((build / FACTORY).read_bytes()).hexdigest()
    assert facts["factory"] == (FACTORY, 4096, m["factory"]["sha256"])


def test_the_signed_urls_carry_the_release_names(build, tmp_path, tool):
    release_check.write_manifest("PlonkWave", RUN, MAIN, build, tmp_path / "out")
    _, m = tool.load_manifest(tmp_path / "out" / "manifest.json")
    assert m["factory"]["url"] == f"https://flash.plonklab.com/files/plonkwave/1.0.1/{FACTORY}"
    assert m["ota"]["url"] == f"https://ota.plonklab.com/files/plonkwave/1.0.1/{LAUNCHER}"


def test_both_images_are_copied_beside_the_manifest_for_the_sign_job(build, tmp_path):
    release_check.write_manifest("PlonkWave", RUN, MAIN, build, tmp_path / "out")
    for name in (FACTORY, LAUNCHER):
        assert (tmp_path / "out" / name).read_bytes() == (build / name).read_bytes()


def test_the_written_manifest_signs_and_verifies_end_to_end(build, tmp_path, run):
    release_check.write_manifest("PlonkWave", RUN, MAIN, build, tmp_path / "out")
    keys = tmp_path / "keys"
    assert run("keygen", "--out-dir", keys, "--name", "k") == 0
    m, sig = tmp_path / "out" / "manifest.json", tmp_path / "out" / "manifest.sig"
    assert run("sign", "--manifest", m, "--out", sig, "--key-file", keys / "k.pem", "--pubkey", keys / "k.pub.pem") == 0
    # Exactly what sign.yml runs: the images found by the names the manifest gives.
    assert run("verify", "--manifest", m, "--sig", sig, "--pubkey", keys / "k.pub.pem", "--images", tmp_path / "out") == 0


@pytest.mark.parametrize("info_change, why", [
    ({"commit": OLD}, "the API says"),
    ({"project": "freebird"}, "expected 'plonkwave'"),
    ({"version": "1.0.1-rc1"}, "MAJOR.MINOR.PATCH"),
    ({"version": 101}, "MAJOR.MINOR.PATCH"),
    ({"notes": ["not", "text"]}, "notes must be text"),
])
def test_build_info_that_disagrees_is_refused(build, tmp_path, info_change, why):
    info = json.loads((build / "build-info.json").read_text())
    info.update(info_change)
    (build / "build-info.json").write_text(json.dumps(info))
    with pytest.raises(release_check.Refused, match=why):
        release_check.write_manifest("PlonkWave", RUN, MAIN, build, tmp_path / "out")


def test_a_missing_or_symlinked_image_is_refused(build, tmp_path):
    (build / FACTORY).unlink()
    with pytest.raises(release_check.Refused, match=FACTORY):
        release_check.write_manifest("PlonkWave", RUN, MAIN, build, tmp_path / "out")
    (build / FACTORY).symlink_to(build / LAUNCHER)
    with pytest.raises(release_check.Refused, match=FACTORY):
        release_check.write_manifest("PlonkWave", RUN, MAIN, build, tmp_path / "out")


def test_a_build_with_the_old_names_is_refused(build, tmp_path):
    """firmware.bin / factory.bin say nothing once downloaded (Aaron, 2026-11-29)."""
    (build / LAUNCHER).rename(build / "firmware.bin")
    (build / FACTORY).rename(build / "factory.bin")
    with pytest.raises(release_check.Refused, match="no regular file PlonkWave-Launcher-1.0.1.bin"):
        release_check.write_manifest("PlonkWave", RUN, MAIN, build, tmp_path / "out")


def test_images_named_for_another_version_are_refused(build, tmp_path):
    """The names must match the version the build says it is."""
    info = json.loads((build / "build-info.json").read_text())
    info["version"] = "1.0.2"
    (build / "build-info.json").write_text(json.dumps(info))
    with pytest.raises(release_check.Refused, match="PlonkWave-Launcher-1.0.2.bin"):
        release_check.write_manifest("PlonkWave", RUN, MAIN, build, tmp_path / "out")


def test_a_project_name_that_isnt_the_id_with_capitals_is_refused(build, tmp_path, monkeypatch):
    projects = release_check.load_projects()
    projects["PlonkWave"] = dict(projects["PlonkWave"], name="Plonk_Wave")
    monkeypatch.setattr(release_check, "load_projects", lambda: projects)
    with pytest.raises(release_check.Refused, match="projects.json PlonkWave"):
        release_check.write_manifest("PlonkWave", RUN, MAIN, build, tmp_path / "out")


def test_the_approver_sees_version_commit_and_both_files(build, tmp_path):
    facts = release_check.write_manifest("PlonkWave", RUN, MAIN, build, tmp_path / "out")
    text = release_check.summary_markdown("PlonkWave", facts)
    assert "**1.0.1**" in text and MAIN[:7] in text and str(RUN) in text
    for name, _, sha in (facts["factory"], facts["ota"]):
        assert f"| {name} |" in text and sha in text
