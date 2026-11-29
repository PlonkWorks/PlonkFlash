# The PlonkFlash server image. grendle builds it from a pinned commit of this repo
# (plonklab-ops: tools/grendle/plonkflash-install-*.sh), then runs it with deploy/compose.yml.
#
# Python 3.13 on Debian 13 (trixie), the same as grendle and the "Debian 13" CI job.
# Pinned by digest: a tag can be moved, a digest can't. Bump on purpose, in the monthly check.
FROM python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/srv \
    PLONKFLASH_DATA_DIR=/data

WORKDIR /srv

# Dependencies first, so a code change doesn't reinstall them.
COPY server/requirements.txt /srv/requirements.txt
RUN pip install --no-cache-dir -r /srv/requirements.txt

COPY plonkmanifest /srv/plonkmanifest
COPY server/app /srv/app
# Only the PUBLIC release keys: the server can check releases, never make one.
COPY keys/release-current.pub.pem keys/release-next.pub.pem /srv/keys/

# Never run as root. uid AND gid 10001 own /data on grendle (the install script sets that up).
# Both pinned: left to itself, useradd picks a group number (999 here) that may already belong
# to a system group on the host.
RUN groupadd --system --gid 10001 plonkflash \
 && useradd --system --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin plonkflash
USER 10001:10001

# One worker: SQLite plus one process is simple and plenty for this site.
# Listens on 127.0.0.1 only (host network), so the only way in is through Caddy, and it
# trusts the client IP Caddy reports from there and nowhere else.
CMD ["uvicorn", "--factory", "app.main:create_app", "--host", "127.0.0.1", "--port", "8100", \
     "--workers", "1", "--proxy-headers", "--forwarded-allow-ips", "127.0.0.1", "--no-server-header"]
