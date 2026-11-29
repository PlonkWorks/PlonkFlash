"""
Publishing a release: what CI's publish job sends, and every check it must pass first.

Order matters, and nothing is written until all of it has passed:

  1. sizes            each file within the limit (checked by the endpoint, while reading)
  2. signature        a trusted key signed the manifest's exact bytes. Before reading any field.
  3. format           the manifest follows docs/MANIFEST.md (the same rules as plonk-release),
                      including that each image URL is /files/<project>/<version>/<safe name>
  4. project          it's a registered project, and the release is for that project's chip + board
  5. images           the ota and factory images are exactly what the manifest describes
  6. version          newer than every release before it (no downgrades); the same version again
                      is fine only if it's byte-for-byte the same release (a re-run of CI)

The server never makes or edits a manifest. It only stores what was signed.
"""
import hashlib
import json
from dataclasses import dataclass

from plonkmanifest import VERSION_RE, problems_in

from app import db, store
from app.signing import signed_by


class PublishError(Exception):
    """Refused, with the HTTP status to answer and a plain-words reason."""

    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


@dataclass
class Upload:
    manifest: bytes
    signature: bytes
    firmware: bytes
    factory: bytes


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def publish(conn, settings, trusted_keys, upload: Upload) -> dict:
    # 2. The signature, first. An unsigned or forged upload stops here, unread.
    key = signed_by(trusted_keys, upload.manifest, upload.signature)
    if key is None:
        raise PublishError(400, "the manifest isn't signed by a trusted release key")

    # 3. The format, with the very rules plonk-release uses.
    try:
        manifest = json.loads(upload.manifest.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise PublishError(400, "the manifest isn't valid UTF-8 JSON")
    problems = problems_in(manifest)
    if problems:
        raise PublishError(400, "the manifest breaks the format: " + "; ".join(problems))

    # 4. A registered project, and this release is for its chip and board.
    project = db.get_project(conn, manifest["project"])
    if project is None:
        raise PublishError(404, f"no project '{manifest['project']}' here (add it with the admin tool first)")
    if (manifest["chip"], manifest["board"]) != (project["chip"], project["board"]):
        raise PublishError(400, f"this release is for {manifest['chip']} / {manifest['board']}, "
                                f"but {project['id']} is {project['chip']} / {project['board']}")

    # 5. The images are exactly what was signed.
    for name, data in (("ota", upload.firmware), ("factory", upload.factory)):
        want = manifest[name]
        if len(data) != want["size"] or _sha256(data) != want["sha256"]:
            raise PublishError(400, f"the {name} image doesn't match the signed manifest "
                                    f"(size {len(data)} vs {want['size']})")

    # 6. Newer than everything before it. The same version twice: only a byte-identical re-run.
    version = manifest["version"]
    existing = db.get_release(conn, project["id"], version)
    if existing is not None:
        if bytes(existing["manifest"]) == upload.manifest:
            return {"project": project["id"], "version": version, "stable": version, "new": False}
        raise PublishError(409, f"{project['id']} {version} is already published, and this is different")
    major, minor, patch = (int(x) for x in VERSION_RE.fullmatch(version).groups())
    newest = conn.execute(
        "SELECT version, major, minor, patch FROM releases WHERE project_id = ? "
        "ORDER BY major DESC, minor DESC, patch DESC LIMIT 1", (project["id"],)).fetchone()
    if newest is not None and (major, minor, patch) <= (newest["major"], newest["minor"], newest["patch"]):
        raise PublishError(409, f"{version} isn't newer than {newest['version']}: never a downgrade")

    # All checks passed: store the files, then record the release, in that order. If the
    # database step fails, the files are harmless: nothing points at them.
    for name, data in (("manifest.json", upload.manifest), ("manifest.sig", upload.signature),
                       ("firmware.bin", upload.firmware), ("factory.bin", upload.factory)):
        try:
            store.store_file(settings.files_dir, project["id"], version, name, data)
        except store.AlreadyThere:
            raise PublishError(409, f"{name} for {project['id']} {version} is already stored, differently")

    with conn:   # one transaction: the release, the channel and the audit line, or none of them
        conn.execute(
            """INSERT INTO releases (project_id, version, major, minor, patch, manifest, signature,
                                     key_fingerprint, notes, released, published_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (project["id"], version, major, minor, patch, upload.manifest, upload.signature,
             key.fingerprint, manifest.get("notes", ""), manifest["released"], db.now()))
        conn.execute(
            """INSERT INTO channels (project_id, name, version) VALUES (?, 'stable', ?)
               ON CONFLICT (project_id, name) DO UPDATE SET version = excluded.version""",
            (project["id"], version))
        source = manifest.get("source")
        db.audit(conn, "publish", f"{project['id']} {version} signed by {key.fingerprint}"
                                  + (f", built by {source['repo']}@{source['commit'][:7]} run {source['run_id']}" if source else ""))
    return {"project": project["id"], "version": version, "stable": version, "new": True}
