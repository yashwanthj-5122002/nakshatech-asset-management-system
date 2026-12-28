# Local HTTPS

`docker compose up -d --build` starts the protected (compiled) frontend. No extra
Compose file or certificate step is needed.

| Address | Served by |
|---|---|
| https://localhost:8188/login | `nginx-https`: compiled build, security headers, no source files |
| your existing HTTP addresses | unchanged |
| https://localhost:8189 | `nginx-https`: Vite over HTTPS, only with `docker-compose.https.yml` |

`nginx-https` and `frontend-protected` are separate from the existing `nginx`
service. No existing service depends on them.

## Certificate

Created on first start, unique to your machine, stored in the `tls_certs` Docker
volume, never in Git. It is replaced at container start if missing, broken or
within 30 days of expiry (`docker compose restart nginx-https`). To keep it in a host
folder instead, set `LOCAL_TLS_CERT_DIR`.

The browser warns until you trust the certificate. Docker cannot do that for you.
Optional, Windows, once (and again after renewal):

    .\scripts\make-local-cert.ps1 -FromDocker -Trust

## Port 8188 already in use

Only `nginx-https` fails, with
`Bind for 127.0.0.1:8188 failed: port is already allocated`. The command reports
an error, but the other services run. Nothing is stopped or moved for you.

If another program holds 8188, stop it yourself or put `ERP_HTTPS_PORT=8190` in
`.env`.

If your own override maps the existing `nginx` to 8188
(`docker-compose.asset-local.yml`, `docker-compose.sathwik-ports.yml`), move that
HTTP port on your machine only. Create `docker-compose.local.yml` (git-ignored),
choosing a free port:

    services:
      nginx:
        ports: !override
          - "127.0.0.1:8190:80"

Load it last. A bare `docker compose` only picks it up through `COMPOSE_FILE` in
`.env`, so list your files there, keeping the ones you already use:

    COMPOSE_PATH_SEPARATOR=;
    COMPOSE_FILE=docker-compose.yml;docker-compose.override.yml;<yours>;docker-compose.local.yml

Before the first `up`, check which volumes and ports will be used:
`docker compose config`. An old `http://localhost:8188/...` link redirects to HTTPS.

## Updating the frontend

`docker compose up -d --build` rebuilds the protected build. New React pages and
routes need no `nginx` change, with two exceptions:

- A route whose last segment contains a dot (`/users/a.b`) returns 404.
- A new file in `frontend/public` must be under `assets/`, `data/` or `geo/`, or
  be a root `.geojson`. Anything else needs a line in `nginx/https-local.conf`.

## Rollback

Revert the commit that added this file, delete any `docker-compose.local*.yml`
and the `COMPOSE_FILE` line that names it, then run
`docker compose up -d --build --remove-orphans` with your usual Compose files.
Database, Redis and MinIO volumes are not touched. Never add `-v` to `down`.
