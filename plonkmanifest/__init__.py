"""
plonkmanifest: the release manifest's rules (docs/MANIFEST.md), in ONE place.

Used by tools/plonk-release (which makes, signs and checks manifests) and by the PlonkFlash
server (which checks them at publish time), so the two can never disagree. Standard library
only, because plonk-release runs in the release "sign" job, which must not run third-party code.
"""
import datetime
import json
import re

SCHEMA = 1

# --- the rules from docs/MANIFEST.md --------------------------------------------------------
PROJECT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
VERSION_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")  # no leading zeros, no suffix
CHIP_RE = re.compile(r"^ESP32(-[A-Z0-9]+)?$")
BOARD_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
RELEASED_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
NOTES_MAX = 1000

REQUIRED = ["schema", "project", "version", "chip", "board", "released", "ota", "factory"]
OPTIONAL = ["source", "notes"]
FIELD_ORDER = REQUIRED + OPTIONAL          # the order make-manifest writes them in
IMAGE_FIELDS = ["url", "size", "sha256"]
SOURCE_FIELDS = ["repo", "commit", "run_id"]

DEFAULT_OTA_BASE = "https://ota.plonklab.com"
DEFAULT_FACTORY_BASE = "https://flash.plonklab.com"

# --- image file names -----------------------------------------------------------------------
# Where an image lives: https://<host>/files/<project>/<version>/<file>. The server serves each
# release's images under exactly the file names its signed manifest gives.
FILE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}\.bin$")
URL_RE = re.compile(r"^https://[a-z0-9.-]+(:[0-9]+)?/files/(?P<project>[^/]+)/(?P<version>[^/]+)/(?P<file>[^/]+)$")

# Every release made by the release pipeline names its images <Name>-<type>-<version>.bin, so a
# downloaded file says what it is (Aaron, 2026-11-29, for every project):
#   PlonkWave-factory-1.0.2.bin    the complete install: bootloader + partition table + app, at 0x0
#   PlonkWave-Launcher-1.0.2.bin   the app on its own: a launcher's SD install, and OTA
# <Name> is the project id with its capitals (PlonkWave for plonkwave). Releases signed before
# this rule keep the names their manifest gives (PlonkWave 1.0.1: firmware.bin, factory.bin).
IMAGE_TYPE = {"factory": "factory", "ota": "Launcher"}
DISPLAY_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,31}$")


def image_file_names(name, project, version):
    """{"factory": "<Name>-factory-<version>.bin", "ota": "<Name>-Launcher-<version>.bin"}."""
    if not (isinstance(name, str) and DISPLAY_NAME_RE.fullmatch(name) and name.lower() == project):
        raise ValueError(f"{name!r} must be the project id {project!r} with capitals, like PlonkWave")
    if not (isinstance(version, str) and VERSION_RE.fullmatch(version)):
        raise ValueError(f"version {version!r} isn't MAJOR.MINOR.PATCH")
    return {image: f"{name}-{kind}-{version}.bin" for image, kind in IMAGE_TYPE.items()}


def image_file_name(url):
    """The file name at the end of an image URL that passed problems_in()."""
    return URL_RE.fullmatch(url).group("file")


def is_whole_number(value):
    # bool is an int in Python; True must not count as a size of 1.
    return isinstance(value, int) and not isinstance(value, bool)


def manifest_bytes(manifest):
    """The one way make-manifest serializes: fixed field order, 2-space indent, final newline."""
    ordered = {key: manifest[key] for key in FIELD_ORDER if key in manifest}
    return (json.dumps(ordered, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


# --- validation -----------------------------------------------------------------------------
def problems_in(manifest):
    """Every way this manifest breaks docs/MANIFEST.md, as a list of sentences (empty = valid)."""
    if not isinstance(manifest, dict):
        return ["the manifest must be a JSON object"]
    problems = []
    for key in REQUIRED:
        if key not in manifest:
            problems.append(f"missing field '{key}'")
    for key in manifest:
        if key not in FIELD_ORDER:
            problems.append(f"unknown field '{key}' (a typo would end up signed)")

    def check(key, ok, rule):
        if key in manifest and not ok(manifest[key]):
            problems.append(f"'{key}' is {manifest[key]!r}: {rule}")

    check("schema", lambda v: is_whole_number(v) and v == SCHEMA, f"must be the number {SCHEMA}")
    check("project", lambda v: isinstance(v, str) and PROJECT_RE.fullmatch(v), "1-32 of a-z 0-9 -")
    check("version", lambda v: isinstance(v, str) and VERSION_RE.fullmatch(v),
          "must be MAJOR.MINOR.PATCH, plain numbers (like 1.2.3)")
    check("chip", lambda v: isinstance(v, str) and CHIP_RE.fullmatch(v), "like ESP32 or ESP32-S3")
    check("board", lambda v: isinstance(v, str) and BOARD_RE.fullmatch(v), "1-48 of a-z 0-9 -")
    check("released", lambda v: isinstance(v, str) and RELEASED_RE.fullmatch(v) and _is_real_time(v),
          "must be UTC like 2026-12-05T21:14:00Z")
    check("notes", lambda v: isinstance(v, str) and len(v) <= NOTES_MAX, f"text, at most {NOTES_MAX} characters")

    for image in ("ota", "factory"):
        if image in manifest:
            problems += [f"'{image}': {p}" for p in _image_problems(manifest[image])]
    if not problems:
        problems += _url_layout_problems(manifest)
    if "source" in manifest:
        problems += [f"'source': {p}" for p in _source_problems(manifest["source"])]
    return problems


def _is_real_time(text):
    try:
        datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")
        return True
    except ValueError:
        return False            # matches the pattern but isn't a real date, like month 13


def _image_problems(image):
    if not isinstance(image, dict):
        return ["must be an object with url, size and sha256"]
    problems = [f"missing '{k}'" for k in IMAGE_FIELDS if k not in image]
    problems += [f"unknown field '{k}'" for k in image if k not in IMAGE_FIELDS]
    if "url" in image and not (isinstance(image["url"], str) and image["url"].startswith("https://")):
        problems.append(f"url {image['url']!r} must start with https://")
    if "size" in image and not (is_whole_number(image["size"]) and image["size"] > 0):
        problems.append(f"size {image['size']!r} must be a whole number above 0")
    if "sha256" in image and not (isinstance(image["sha256"], str) and SHA256_RE.fullmatch(image["sha256"])):
        problems.append(f"sha256 {image['sha256']!r} must be 64 lower-case hex digits")
    return problems


def _url_layout_problems(manifest):
    """Each image URL must be where the server serves it: /files/<project>/<version>/<file>, and
    the two files must have different names. Checked only once everything else is valid."""
    problems, names = [], []
    for image in ("ota", "factory"):
        url = manifest[image]["url"]
        match = URL_RE.fullmatch(url)
        if not match:
            problems.append(f"'{image}': url {url!r} must look like https://host/files/<project>/<version>/<file>")
            continue
        if (match["project"], match["version"]) != (manifest["project"], manifest["version"]):
            problems.append(f"'{image}': url {url!r} must be under /files/{manifest['project']}/{manifest['version']}/")
        if not FILE_NAME_RE.fullmatch(match["file"]):
            problems.append(f"'{image}': file name {match['file']!r} must be letters, digits, . _ - ending in .bin")
        names.append(match["file"])
    if len(names) == 2 and names[0] == names[1]:
        problems.append(f"'ota' and 'factory' must have different file names (both are {names[0]!r})")
    return problems


def _source_problems(source):
    if not isinstance(source, dict):
        return ["must be an object with repo, commit and run_id"]
    problems = [f"missing '{k}'" for k in SOURCE_FIELDS if k not in source]
    problems += [f"unknown field '{k}'" for k in source if k not in SOURCE_FIELDS]
    if "repo" in source and not (isinstance(source["repo"], str) and REPO_RE.fullmatch(source["repo"])):
        problems.append(f"repo {source['repo']!r} must look like Owner/Name")
    if "commit" in source and not (isinstance(source["commit"], str) and COMMIT_RE.fullmatch(source["commit"])):
        problems.append(f"commit {source['commit']!r} must be 40 lower-case hex digits")
    if "run_id" in source and not (is_whole_number(source["run_id"]) and source["run_id"] > 0):
        problems.append(f"run_id {source['run_id']!r} must be a whole number above 0")
    return problems
