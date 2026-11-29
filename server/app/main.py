"""
The PlonkFlash web app: one process behind grendle's Caddy, serving flash.plonklab.com and
ota.plonklab.com.

    GET  /                                      the project cards (public projects)
    GET  /p/<project>                           a project's page, with the Flash button
    GET  /p/<project>/webflash.json             what esp-web-tools reads to flash it over USB
    GET  /files/<project>/<version>/<file>      the release files (immutable)
    GET  /ota/v1/<project>/<channel>/manifest.json (+ .sig)   what devices check
    POST /api/v1/publish                        CI's publish job (token + signed release)
    GET  /healthz                               for Hermod's monitoring

Private projects (accounts, grants) arrive in step 4c. Until then they're simply not served.
"""
import hashlib
import hmac
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from plonkmanifest import VERSION_RE

from app import config, db, store
from app.paths import safe_component
from app.publish import PublishError, Upload, publish
from app.signing import load_trusted_keys

HERE = Path(__file__).resolve().parent
ESP_WEB_TOOLS = "esp-web-tools-10.5.2"     # vendored under static/vendor/, see its README

# Every response gets these. Scripts only from this server: no CDN, no inline script.
# style-src allows inline styles because esp-web-tools' dialog sets them; that can't run code.
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                               "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
                               "base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Strict-Transport-Security": "max-age=31536000",
    "Permissions-Policy": "serial=(self), usb=(), camera=(), microphone=(), geolocation=()",
}
IMMUTABLE = "public, max-age=31536000, immutable"    # a published version never changes

# Static files (the stylesheet, fonts, the flasher) change with a deploy but keep their names.
# Without these two rules a browser shows the new pages with its cached OLD stylesheet, and the
# site looks broken until Ctrl+F5 (that happened on 2026-11-29, after the plonklab.com restyle):
#   - pages link to them as /static/<file>?v=<hash of the file>, so a changed file is a new URL,
#     and whatever a browser cached under the old one is never used (static_url below)
#   - every /static/ response says "no-cache": a browser may keep a copy but must ask first,
#     which costs a 304 when nothing changed. That covers what a page can't put a hash on, such
#     as the fonts that site.css loads.
STATIC_CACHE = "no-cache"


def create_app(settings: config.Settings | None = None) -> FastAPI:
    settings = settings or config.from_env()
    trusted_keys = load_trusted_keys(settings.trusted_keys)       # fails at start, not at publish
    app = FastAPI(title="PlonkFlash", docs_url=None, redoc_url=None, openapi_url=None)
    templates = Jinja2Templates(directory=HERE / "templates")
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")

    static_hashes: dict[str, str] = {}

    def static_url(path: str) -> str:
        """The URL a page uses for a static file: /static/<path>?v=<first 12 hex digits of its
        sha256>. The files are part of the image and don't change while it runs, so each one is
        hashed once."""
        if path not in static_hashes:
            static_hashes[path] = hashlib.sha256((HERE / "static" / path).read_bytes()).hexdigest()[:12]
        return f"/static/{path}?v={static_hashes[path]}"

    templates.env.globals["static_url"] = static_url

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        if request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = STATIC_CACHE
        return response

    def conn():
        return db.session(settings.database)

    def public_project(c, project_id):
        """The project, if it exists AND is public. Anything else is a plain 404 (4a has no logins)."""
        try:
            safe_component(project_id)
        except ValueError:
            raise HTTPException(404)
        project = db.get_project(c, project_id)
        if project is None or project["visibility"] != "public":
            raise HTTPException(404)
        return project

    # --- pages ---------------------------------------------------------------------------
    @app.get("/")
    def index(request: Request):
        with conn() as c:
            projects = db.public_projects(c)
        return templates.TemplateResponse(request, "index.html", {"projects": projects})

    @app.get("/p/{project_id}")
    def project_page(request: Request, project_id: str):
        with conn() as c:
            project = public_project(c, project_id)
            stable = db.channel_release(c, project["id"])
            releases = db.releases_of(c, project["id"])
        images = {r["version"]: store.image_names(r) for r in releases}
        return templates.TemplateResponse(request, "project.html", {
            "project": project, "stable": stable, "releases": releases, "images": images,
            "esp_web_tools": ESP_WEB_TOOLS})

    @app.get("/p/{project_id}/webflash.json")
    def webflash_manifest(project_id: str):
        """esp-web-tools' manifest: write the factory image (bootloader + partitions + app) at 0x0."""
        with conn() as c:
            project = public_project(c, project_id)
            stable = db.channel_release(c, project["id"])
        if stable is None:
            raise HTTPException(404)
        return JSONResponse({
            "name": project["name"],
            "version": stable["version"],
            # Offer "erase everything" as an opt-in checkbox. Flashing without it keeps the
            # board's saved settings (PlonkWave keeps NVS outside the image's reach).
            "new_install_prompt_erase": True,
            "builds": [{
                "chipFamily": project["chip"],
                "parts": [{"path": f"/files/{project['id']}/{stable['version']}/{store.image_names(stable)['factory']}",
                           "offset": 0}],
            }],
        }, headers={"Cache-Control": "no-cache"})

    # --- release files -------------------------------------------------------------------
    @app.get("/files/{project_id}/{version}/{name}")
    def release_file(project_id: str, version: str, name: str):
        # The URL only CHOOSES a release and a file. The path is built from values this code and
        # the database own: the name on disk from our own list (store.RELEASE_FILES), and the
        # project + version from the stored release row. So nothing typed into a URL ever reaches
        # the filesystem, even if a check below were ever wrong. (CodeQL's path-injection rule
        # flagged an earlier version, which joined the URL's own strings, guarded only by checks.)
        # The URL's file name must be one this release's signed manifest gives (PlonkWave 1.0.2:
        # PlonkWave-factory-1.0.2.bin; 1.0.1, signed before the naming rule: factory.bin).
        if not VERSION_RE.fullmatch(version):
            raise HTTPException(404)
        with conn() as c:
            project = public_project(c, project_id)
            release = db.get_release(c, project["id"], version)
        if release is None:
            raise HTTPException(404)
        on_disk = store.public_names(release).get(name)
        if on_disk is None:
            raise HTTPException(404)
        stored_name = store.RELEASE_FILES[store.RELEASE_FILES.index(on_disk)]
        try:
            path = store.release_path(settings.files_dir, release["project_id"], release["version"], stored_name)
        except ValueError:
            raise HTTPException(404)
        if not path.is_file():
            raise HTTPException(404)
        media = "application/json" if stored_name == "manifest.json" else "application/octet-stream"
        return FileResponse(path, media_type=media, headers={"Cache-Control": IMMUTABLE})

    @app.get("/ota/v1/{project_id}/{channel}/{name}")
    def ota_manifest(project_id: str, channel: str, name: str):
        if channel not in ("stable", "beta") or name not in ("manifest.json", "manifest.sig"):
            raise HTTPException(404)
        with conn() as c:
            project = public_project(c, project_id)
            release = db.channel_release(c, project["id"], channel)
        if release is None:
            raise HTTPException(404)
        data = bytes(release["manifest"] if name == "manifest.json" else release["signature"])
        media = "application/json" if name == "manifest.json" else "application/octet-stream"
        return Response(data, media_type=media, headers={"Cache-Control": "no-cache"})

    # --- publishing ----------------------------------------------------------------------
    @app.post("/api/v1/publish")
    async def publish_endpoint(request: Request):
        # Token and size BEFORE the body is parsed: a stranger can't make us read 64 MB.
        if not settings.publish_token:
            raise HTTPException(503, "publishing is turned off here (no token configured)")
        sent = request.headers.get("authorization", "")
        if not hmac.compare_digest(sent.encode(), f"Bearer {settings.publish_token}".encode()):
            raise HTTPException(401, "wrong or missing publish token")
        limit = 4 * settings.max_file_bytes + 64 * 1024
        try:
            declared = int(request.headers.get("content-length", "0"))
        except ValueError:
            declared = limit + 1
        if declared > limit:
            raise HTTPException(413, "upload too big")

        form = await request.form(max_files=4, max_fields=4)
        parts = {}
        for field in ("manifest", "signature", "firmware", "factory"):
            item = form.get(field)
            if item is None or isinstance(item, str):
                raise HTTPException(400, f"missing file '{field}'")
            data = await item.read(settings.max_file_bytes + 1)
            if len(data) > settings.max_file_bytes:
                raise HTTPException(413, f"'{field}' is bigger than {settings.max_file_bytes} bytes")
            parts[field] = data
        upload = Upload(parts["manifest"], parts["signature"], parts["firmware"], parts["factory"])
        with conn() as c:
            try:
                result = publish(c, settings, trusted_keys, upload)
            except PublishError as e:
                raise HTTPException(e.status, e.reason)
        return JSONResponse(result, status_code=201 if result["new"] else 200)

    @app.get("/healthz")
    def healthz():
        with conn() as c:
            c.execute("SELECT 1").fetchone()
        return {"ok": True}

    return app
