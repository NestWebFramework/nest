# syntax=docker/dockerfile:1.7
#
# One image for any Nest application that lives in its own repository beside Nest.
# Built from the application's folder, with Nest given as a second context:
#
#   docker build -f ../nest/deploy/Dockerfile --build-context nest=../nest \
#     --build-context nest-saga=../nest-saga --build-context nest-transport=../nest-transport \
#     --build-context nest-atlas=../nest-atlas --build-context nest-site-modules=../nest-site-modules \
#     --build-context nest-site-themes=../nest-site-themes --build-context nest-search=../nest-search -t morlaca .
#
# The private packages' repositories (nest-saga, nest-transport...) are contexts too, beside Nest
# as the application's path sources expect them; nest-images passes them (an empty folder for
# what an application does not use is fine).
# (an application's deploy/compose.yml does the same). The application's uv.lock fixes
# every version; Nest's packages are installed from /src/nest, where its pyproject's
# path sources (../nest) point. The workspace is /data: mount a volume there.
#
# An application may live in a folder of its repository (a game's site beside its world):
# APP_HOME names the repository's folder under /src (so its path sources still reach
# ../../nest) and APP_DIR the application in it (--build-arg APP_HOME=voievodate APP_DIR=portal).
#
# Every image says what it is made of, in /src/release.json: the application and its version,
# each package installed and its version, the repositories' commits (NEST_REVISIONS, given by
# nest-images), when it was built. A keeper compares two of them before an upgrade.

ARG PYTHON=3.13

FROM ghcr.io/astral-sh/uv:0.13.8 AS uv

FROM python:${PYTHON}-slim AS build
ARG APP_HOME=app
ARG APP_DIR=.
ARG NEST_REVISIONS=""
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY --from=nest . /src/nest
COPY --from=nest-saga . /src/nest-saga
COPY --from=nest-transport . /src/nest-transport
COPY --from=nest-atlas . /src/nest-atlas
COPY --from=nest-site-modules . /src/nest-site-modules
COPY --from=nest-site-themes . /src/nest-site-themes
COPY --from=nest-search . /src/nest-search
COPY . /src/${APP_HOME}
WORKDIR /src/${APP_HOME}/${APP_DIR}
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev
# the release: what this image is made of (read by the application's agent and by a keeper)
RUN NEST_REVISIONS="${NEST_REVISIONS}" .venv/bin/python - <<'PY'
import datetime, importlib.metadata as md, json, os, re
from pathlib import Path
manifest = Path("module.yml").read_text(encoding="utf-8")
field = lambda key: (re.search(rf"^  {key}: *\"?([^\"\n#]+)", manifest, re.M) or [None, ""])[1].strip()
revisions = dict(x.split("=", 1) for x in os.environ.get("NEST_REVISIONS", "").split() if "=" in x)
release = {
    "application": field("name"),
    "version": field("version"),
    "built": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
    "revisions": revisions,
    "packages": dict(sorted({d.metadata["Name"]: d.version for d in md.distributions()}.items())),
}
Path("/src/release.json").write_text(json.dumps(release, indent=1) + "\n", encoding="utf-8")
PY

FROM python:${PYTHON}-slim
ARG APP_HOME=app
ARG APP_DIR=.
# PG_CLIENT=1: the Postgres client (pg_dump, pg_restore), so nest backup and nest restore carry
# a Postgres database too (nest-images gives it to an application that may bind db-postgres)
ARG PG_CLIENT=""
RUN if [ -n "$PG_CLIENT" ]; then \
      apt-get update && apt-get install -y --no-install-recommends postgresql-client \
      && rm -rf /var/lib/apt/lists/*; \
    fi
# the commits this image is built from (nest-images gives them): shown in every footer
ARG NEST_REVISION=""
ENV NEST_REVISION=${NEST_REVISION}
RUN groupadd --system --gid 10001 nest \
 && useradd --system --uid 10001 --gid nest --home-dir /data --no-create-home nest \
 && mkdir -p /data && chown nest:nest /data
COPY --from=build --chown=root:root /src /src
COPY --chmod=0755 --from=nest deploy/entrypoint.sh /usr/local/bin/nest-entrypoint
ENV NEST_APP=/src/${APP_HOME}/${APP_DIR} \
    NEST_RELEASE=/src/release.json \
    PATH=/src/${APP_HOME}/${APP_DIR}/.venv/bin:$PATH \
    NEST_APP_WORKSPACE=/data \
    NEST_ENV=production \
    PYTHONUNBUFFERED=1 \
    PORT=8000 \
    MALLOC_ARENA_MAX=2 \
    MALLOC_MMAP_THRESHOLD_=131072 \
    MALLOC_TRIM_THRESHOLD_=131072
# (glibc's allocator: a large block (a whole view written, a page's stream buffer) mapped on its own
# and given back when freed, not left as holes the process keeps; two arenas, not one per thread)
USER nest
WORKDIR /src/${APP_HOME}/${APP_DIR}
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os,urllib.request;urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/healthz',timeout=4)"
ENTRYPOINT ["nest-entrypoint"]
CMD ["serve"]
