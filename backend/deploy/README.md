# Reader pairing, private downloads and explanations

The frontend defaults to `https://api.sknitterinstance.com/reader`.
Use `VITE_READER_API_URL` only for an explicit override.
Caddy already serves this hostname over HTTPS. Keep its current DNS, TLS and
other applications intact. The reader listens only on `127.0.0.1:18129`.

## Install a release

Use a supported Node LTS satisfying `backend/package.json`, installed at
`/opt/jp-reader/node/bin/node` on the Linux VPS. The backend uses Node built-ins.
Systemd starts a temporary unprivileged account for the API.

1. Transfer only `backend/package.json`, `backend/src/`, `backend/admin/` and `backend/deploy/`
   to a new root-owned `/opt/jp-reader/releases/<id>/`, preserving the
   `backend/` prefix. Use mode 0755 for directories and 0644 for source files.
   Check the artifact's SHA-256 before extracting.
2. Keep `/etc/jp-reader.env` root-owned with mode 0600. Set
   a dedicated `OPENROUTER_API_KEY` with a $20 monthly limit privately and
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
after changing its environment. Avoid rolling back to builds predating pairing,
which would reopen anonymous inference. The persistent device database lives in
`/var/lib/jp-reader/devices.sqlite` outside the releases. Protect any backups.

## Pair or revoke a browser

Run over SSH as root. The helper runs as the service user. Only the issue
command prints the secret. Keep its output out of logs and shell history.

```sh
admin=/opt/jp-reader/current/backend/deploy/devices.sh
bash "$admin" issue iPad --ttl-hours 24
bash "$admin" list
bash "$admin" revoke 3  # replace 3 with the intended device ID
```

Issue one code per browser profile or installed app. Enter it under **Pair this
device** in Library while online. A code defaults to 24 hours and is accepted
for one credential only. A dropped response can be retried in the same browser.
The browser stores the credential in a separate IndexedDB database. The server
stores digests. The code's expiration does not expire a paired device.
Revoke a lost device by ID or choose **Device paired → Revoke this device**
locally. Revocation prevents future online use and leaves local copies intact.
The Anki trial has independent pairing.

## Keep R2 private

Deploy `app/` through Pages with its Wrangler configuration and Functions
directory. Only production should have the `BOOKS` R2 binding. Leave the
managed public domain disabled and the bucket free of public custom domains.
Use authenticated S3 access for the publishing pipeline. Never copy that
credential into the reader or VPS. Keep ignored local dictionary exports
out of the static build.

The browser sends its bearer token to `/reader/api/assets` with a book stem
or dictionary version. The response grants one optional one-byte freshness
check and one full download within two minutes. Only the ticket goes to
`/reader-download` in the `X-Reader-Ticket` header. The function redeems
it at `/reader/api/redeem`, then streams the selected object directly.
Do not log request bodies or credentials. Check that an anonymous request
returns 401 and a paired browser can download and reopen a book offline.

## Connect the existing site

Install `backend/deploy/Caddyfile` as `/etc/caddy/jp-reader.caddy`. Inside
the existing `api.sknitterinstance.com` site, insert
`import /etc/caddy/jp-reader.caddy` once before its default proxy. Back up
the site configuration first. Verify that only the named reader paths changed.

```sh
caddy validate --config /etc/caddy/Caddyfile && systemctl reload caddy
curl -fsS https://api.sknitterinstance.com/reader/health
curl -i -X OPTIONS https://api.sknitterinstance.com/reader/api/explain \
  -H 'Origin: https://jp-ebook-reader.pages.dev' \
  -H 'Access-Control-Request-Method: POST' \
  -H 'Access-Control-Request-Headers: content-type, authorization'
```

Expect a healthy response and a successful preflight allowing the reader.
Check the original site's health as well. Verify streaming with a synthetic
request before deploying the reader frontend. To undo the routing change,
remove the import, validate the existing site and reload Caddy.
