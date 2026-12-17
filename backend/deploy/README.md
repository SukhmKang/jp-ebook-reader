# Reader explanation service

The frontend defaults to `https://api.sknitterinstance.com/reader`.
Use `VITE_READER_API_URL` only for an explicit override.
Caddy already serves this hostname over HTTPS. Keep its current DNS, TLS and
other applications intact. The reader listens only on `127.0.0.1:18129`.

## Install a release

Use a supported Node LTS satisfying `backend/package.json`, installed at
`/opt/jp-reader/node/bin/node` on the Linux VPS. The backend uses Node built-ins.
Systemd starts a temporary unprivileged account for the API.

1. Transfer only `backend/package.json`, `backend/src/` and `backend/deploy/`
   to a new root-owned `/opt/jp-reader/releases/<id>/`, preserving the
   `backend/` prefix. Use mode 0755 for directories and 0644 for source files.
   Check the artifact's SHA-256 before extracting.
2. Keep `/etc/jp-reader.env` root-owned with mode 0600. Set
   `OPENROUTER_API_KEY` privately and
   `ALLOWED_ORIGINS=https://jp-ebook-reader.pages.dev`, one assignment per
   line. Keep the key out of the archive, Vite variables and shell history.
3. Run the following as root, setting `release` to the actual directory.

```sh
release=/opt/jp-reader/releases/RELEASE_ID
bash "$release/backend/deploy/release.sh"
systemd-analyze verify /etc/systemd/system/jp-reader.service
```

The script atomically switches `/opt/jp-reader/current`, restarts only
`jp-reader.service`, and checks health, the private listener and CORS.
It restores the previous release if activation fails. For a manual rollback,
run the same command with the previous release directory. Restart the service
after changing its environment.

## Connect the existing site

Install `backend/deploy/Caddyfile` as `/etc/caddy/jp-reader.caddy`. Inside
the existing `api.sknitterinstance.com` site, insert
`import /etc/caddy/jp-reader.caddy` once before its default proxy. Back up
the site configuration first. Verify that only the two reader paths changed.

```sh
caddy validate --config /etc/caddy/Caddyfile && systemctl reload caddy
curl -fsS https://api.sknitterinstance.com/reader/health
curl -i -X OPTIONS https://api.sknitterinstance.com/reader/api/explain \
  -H 'Origin: https://jp-ebook-reader.pages.dev' \
  -H 'Access-Control-Request-Method: POST' \
  -H 'Access-Control-Request-Headers: content-type'
```

Expect a healthy response and a successful preflight allowing the reader.
Check the original site's health as well. Verify streaming with a synthetic
request before deploying the reader frontend. To undo the routing change,
remove the import, validate the existing site and reload Caddy.
