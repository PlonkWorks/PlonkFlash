#!/usr/bin/env python3
"""
release_check.py: the "check" job of sign.yml. It decides whether a firmware build may be signed
BEFORE anyone is asked to approve it, then writes the manifest that gets signed.

    release_check.py provenance --repo PlonkWave --run-id 123
        Asks GitHub's API (not the build) about the run, and refuses unless ALL of these hold:
          - the repo is in ci/projects.json
          - the run is that repo's own release workflow (projects.json "workflow")
          - it was triggered by a push to main, and it succeeded
          - it's the NEWEST run on main that built a release: later runs that built nothing
            (VERSION already published) don't count, but a newer release build makes this one
            unsignable, so an older release can't be replayed. (The server also refuses any
            version that isn't newer.) Uses only the Actions API, all this token may read.
          - it uploaded the release artifact (projects.json "artifact"), and that hasn't expired
        Prints head_sha=... and artifact=... for $GITHUB_OUTPUT.

    release_check.py manifest --repo PlonkWave --run-id 123 --head-sha SHA --images DIR --out DIR
        After the artifact is downloaded into DIR: checks build-info.json agrees with what the API
        said, and that the two images carry the release names (<Name>-factory-<version>.bin and
        <Name>-Launcher-<version>.bin, plonkmanifest.image_file_names; Name from projects.json).
        Then writes manifest.json with tools/plonk-release (chip and board from projects.json,
        never from the build), copies the two images beside it, and writes a summary table for
        the approver.

Standard library only (plus tools/plonk-release): this runs next to the artifact of a build that
ran third-party code, so it trusts nothing in that artifact beyond the two images it measures.

Environment: GH_TOKEN (Actions: read on the firmware repo), GITHUB_API_URL (default
https://api.github.com), GITHUB_STEP_SUMMARY (where the approver's table goes, if set).
"""
import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
PROJECTS = ROOT / "ci" / "projects.json"
TOOL = ROOT / "tools" / "plonk-release"
OWNER = "PlonkWorks"
RECENT_RUNS = 30   # how far back to look for the newest release build (release runs per main push)

sys.path.insert(0, str(ROOT))
from plonkmanifest import VERSION_RE, image_file_names  # noqa: E402


class Refused(Exception):
    """Not signable. The message is what the approver (and the run log) will read."""


# --- GitHub's API ----------------------------------------------------------------------------
class Api:
    """The few GitHub API calls this needs. Tests swap in a fake with the same get_json()."""

    def __init__(self, token: str, base: str = "https://api.github.com"):
        if not token:
            raise Refused("no GH_TOKEN: the check job needs FIRMWARE_READ_TOKEN")
        self.token = token
        self.base = base.rstrip("/")

    def get_json(self, path: str):
        request = urllib.request.Request(self.base + path, headers={
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as e:
            # A clear refusal, not a traceback. 403/404 usually means the token can't see this.
            raise Refused(f"GitHub's API answered {e.code} for {path} "
                          "(is FIRMWARE_READ_TOKEN allowed to read this repo's Actions?)")


def load_projects():
    return json.loads(PROJECTS.read_text())["repos"]


def project_for(repo: str) -> dict:
    projects = load_projects()
    if repo not in projects:
        raise Refused(f"{repo} isn't in ci/projects.json: sign.yml only signs for "
                      + ", ".join(sorted(projects)))
    return projects[repo]


# --- provenance ------------------------------------------------------------------------------
def check_provenance(api, repo: str, run_id: int) -> dict:
    """Refuse unless the run is a successful release build of main as it is now."""
    cfg = project_for(repo)
    full = f"{OWNER}/{repo}"
    run = api.get_json(f"/repos/{full}/actions/runs/{run_id}")

    def need(ok, why):
        if not ok:
            raise Refused(f"run {run_id} of {full} can't be signed: {why}")

    need(run.get("repository", {}).get("full_name") == full, "it belongs to another repo")
    # "path" can carry a ref suffix ("...release.yml@refs/heads/main"); the file is what counts.
    need(run.get("path", "").split("@")[0] == cfg["workflow"],
         f"it's {run.get('path')!r}, not the release workflow {cfg['workflow']}")
    need(run.get("event") == "push", f"it was triggered by {run.get('event')!r}, not a push to main")
    need(run.get("head_branch") == "main", f"it built {run.get('head_branch')!r}, not main")
    need(run.get("status") == "completed" and run.get("conclusion") == "success",
         f"it hasn't succeeded (status {run.get('status')}, conclusion {run.get('conclusion')})")

    # Only the NEWEST release build of main can be signed (Aaron's choice B, 2026-11-29). Walk
    # the workflow's successful push runs on main, newest first; the first one that built a
    # release (it has the artifact, even if that has since expired) must be this run. Runs that
    # built nothing (their VERSION was already published) are skipped. A merge while a version
    # waits to be signed rebuilds it, and then only that newer build can be signed, which is the
    # point: what's signed is what's on main. A replay of an older release is still impossible:
    # a newer release build makes it unsignable here, and the server refuses any version that
    # isn't newer than the last.
    # (Actions API only: the branch API would need Contents: read, which this token lacks.)
    workflow_file = cfg["workflow"].rsplit("/", 1)[-1]
    recent = api.get_json(f"/repos/{full}/actions/workflows/{workflow_file}/runs"
                          f"?branch=main&event=push&status=success&per_page={RECENT_RUNS}")["workflow_runs"]
    newest_release = None
    for candidate in recent:                       # the API lists newest first
        names = [a.get("name") for a in
                 api.get_json(f"/repos/{full}/actions/runs/{candidate['id']}/artifacts")["artifacts"]]
        if cfg["artifact"] in names:
            newest_release = candidate
            break
    need(newest_release is not None,
         f"none of the last {RECENT_RUNS} successful release runs on main built a release")
    need(newest_release.get("id") == run_id and newest_release.get("head_sha") == run.get("head_sha"),
         f"the newest release build of main is run {newest_release.get('id')} (commit "
         f"{str(newest_release.get('head_sha'))[:7]}), and only that one can be signed")

    artifacts = api.get_json(f"/repos/{full}/actions/runs/{run_id}/artifacts")["artifacts"]
    found = [a for a in artifacts if a.get("name") == cfg["artifact"]]
    need(len(found) == 1, f"it has no single artifact named {cfg['artifact']!r}")
    need(not found[0].get("expired"), "its artifact has expired: re-run the release workflow")
    return {"head_sha": run["head_sha"], "artifact": cfg["artifact"],
            "title": (run.get("display_title") or "").strip()}


# --- the manifest ----------------------------------------------------------------------------
def sha256_of(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def need_regular_file(path: pathlib.Path):
    if not path.is_file() or path.is_symlink():
        raise Refused(f"the artifact has no regular file {path.name}")


def write_manifest(repo: str, run_id: int, head_sha: str, images: pathlib.Path, out: pathlib.Path) -> dict:
    cfg = project_for(repo)
    need_regular_file(images / "build-info.json")
    info = json.loads((images / "build-info.json").read_text())
    if info.get("commit") != head_sha:
        raise Refused(f"build-info.json says commit {str(info.get('commit'))[:7]}, the API says {head_sha[:7]}")
    if info.get("project") != cfg["project"]:
        raise Refused(f"build-info.json says project {info.get('project')!r}, expected {cfg['project']!r}")
    version = info.get("version", "")
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        raise Refused(f"build-info.json version {version!r} isn't MAJOR.MINOR.PATCH")
    notes = info.get("notes", "")
    if not isinstance(notes, str):
        raise Refused("build-info.json notes must be text")

    # The images must carry the release names (PlonkWave-factory-1.0.2.bin, ...), because those
    # names end up in the signed URLs and on every downloaded file.
    try:
        names = image_file_names(cfg.get("name"), cfg["project"], version)
    except ValueError as e:
        raise Refused(f"ci/projects.json {repo} \"name\": {e}")
    ota, factory = images / names["ota"], images / names["factory"]
    need_regular_file(ota)
    need_regular_file(factory)

    out.mkdir(parents=True, exist_ok=True)
    argv = [sys.executable, str(TOOL), "make-manifest",
            f"--project={cfg['project']}", f"--version={version}",
            f"--chip={cfg['chip']}", f"--board={cfg['board']}",        # from projects.json, not the build
            f"--ota={ota}", f"--factory={factory}",
            f"--source-repo={OWNER}/{repo}", f"--source-commit={head_sha}", f"--source-run-id={run_id}",
            f"--out={out / 'manifest.json'}"]
    if notes:
        argv.append(f"--notes={notes[:1000]}")
    result = subprocess.run(argv, capture_output=True, text=True)
    if result.returncode != 0:
        raise Refused("plonk-release refused to make the manifest: " + result.stderr.strip())
    for image in (ota, factory):
        shutil.copyfile(image, out / image.name)       # the sign job signs out/ as a whole
    return {"project": cfg["project"], "version": version, "chip": cfg["chip"], "board": cfg["board"],
            "commit": head_sha, "run_id": run_id, "notes": notes,
            "ota": (ota.name, ota.stat().st_size, sha256_of(ota)),
            "factory": (factory.name, factory.stat().st_size, sha256_of(factory))}


def summary_markdown(repo: str, m: dict) -> str:
    """What the approver sees before pressing Approve."""
    return "\n".join([
        f"## Sign {repo} {m['version']}?",
        "",
        "The build passed every provenance check: the release workflow, a push to `main`, "
        "a successful run, and the commit that is `main` right now.",
        "",
        "| | |", "|---|---|",
        f"| Project | `{m['project']}` ({m['chip']} / {m['board']}) |",
        f"| Version | **{m['version']}** |",
        f"| Commit | [`{m['commit'][:7]}`](https://github.com/{OWNER}/{repo}/commit/{m['commit']}) |",
        f"| Build run | [{m['run_id']}](https://github.com/{OWNER}/{repo}/actions/runs/{m['run_id']}) |",
        f"| {m['factory'][0]} | {m['factory'][1]:,} bytes, sha256 `{m['factory'][2]}` |",
        f"| {m['ota'][0]} | {m['ota'][1]:,} bytes, sha256 `{m['ota'][2]}` |",
        f"| Notes | {m['notes'] or '(none)'} |",
        "",
        "Approving signs exactly these two files, then publishes them to flash.plonklab.com.",
    ]) + "\n"


# --- command line ----------------------------------------------------------------------------
def main(argv=None, api=None):
    p = argparse.ArgumentParser(prog="release_check.py")
    sub = p.add_subparsers(dest="command", required=True)
    prov = sub.add_parser("provenance")
    prov.add_argument("--repo", required=True)
    prov.add_argument("--run-id", required=True, type=int)
    man = sub.add_parser("manifest")
    man.add_argument("--repo", required=True)
    man.add_argument("--run-id", required=True, type=int)
    man.add_argument("--head-sha", required=True)
    man.add_argument("--images", required=True, type=pathlib.Path)
    man.add_argument("--out", required=True, type=pathlib.Path)
    args = p.parse_args(argv)
    try:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", args.repo):
            raise Refused(f"{args.repo!r} isn't a repo name")
        if args.command == "provenance":
            api = api or Api(os.environ.get("GH_TOKEN", ""), os.environ.get("GITHUB_API_URL", "https://api.github.com"))
            facts = check_provenance(api, args.repo, args.run_id)
            lines = [f"head_sha={facts['head_sha']}", f"artifact={facts['artifact']}"]
            print("\n".join(lines))
            # Write the step outputs ourselves: piping into `tee` would hide a failure here.
            out = os.environ.get("GITHUB_OUTPUT")
            if out:
                with open(out, "a") as f:
                    f.write("\n".join(lines) + "\n")
        else:
            if not re.fullmatch(r"[0-9a-f]{40}", args.head_sha):
                raise Refused("--head-sha must be a full commit id")
            facts = write_manifest(args.repo, args.run_id, args.head_sha, args.images, args.out)
            text = summary_markdown(args.repo, facts)
            summary = os.environ.get("GITHUB_STEP_SUMMARY")
            if summary:
                with open(summary, "a") as f:
                    f.write(text)
            print(text)
        return 0
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
