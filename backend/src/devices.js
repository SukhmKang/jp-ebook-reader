import { createHash, randomInt, scryptSync } from 'node:crypto'
import { closeSync, constants, fstatSync, mkdirSync, openSync, statSync } from 'node:fs'
import { dirname, isAbsolute } from 'node:path'
import { DatabaseSync } from 'node:sqlite'

const HOUR = 60 * 60 * 1000
const WINDOW = 10 * 60 * 1000
const validToken = token => typeof token === 'string' && /^[0-9a-f]{64}$/.test(token)
const digest = value => createHash('sha256').update(value).digest()
const iso = ms => ms === null ? null : new Date(ms).toISOString()

function privateFile(path) {
  if (!isAbsolute(path)) throw new Error('Expected an absolute device database path')
  const directory = dirname(path)
  mkdirSync(directory, { recursive: true, mode: 0o700 })
  if (statSync(directory).mode & 0o022) throw new Error('Unsafe device database directory')
  // SQLite also places transaction journals here. Never open a shared file
  // or follow a symlink to a different database.
  const fd = openSync(path, constants.O_CREAT | constants.O_RDWR | constants.O_NOFOLLOW, 0o600)
  try {
    const file = fstatSync(fd)
    if (!file.isFile() || file.uid !== process.geteuid() || file.nlink !== 1 || file.mode & 0o077) {
      throw new Error('Expected a private device database owned by the service user')
    }
  } finally {
    closeSync(fd)
  }
}

export function openDeviceStore(path) {
  if (path !== ':memory:') privateFile(path)
  const db = new DatabaseSync(path)
  try {
    db.exec(`
      PRAGMA busy_timeout = 3000;
      CREATE TABLE IF NOT EXISTS settings (
        id INTEGER PRIMARY KEY CHECK (id = 1), salt BLOB NOT NULL
      );
      INSERT OR IGNORE INTO settings VALUES (1, randomblob(32));
      CREATE TABLE IF NOT EXISTS devices (
        id INTEGER PRIMARY KEY, label TEXT NOT NULL,
        issued INTEGER NOT NULL, expires INTEGER NOT NULL, code BLOB UNIQUE NOT NULL,
        paired INTEGER, token BLOB UNIQUE, revoked INTEGER
      );
      CREATE TABLE IF NOT EXISTS misses (peer BLOB NOT NULL, at INTEGER NOT NULL);
    `)
    return deviceStore(db)
  } catch (error) {
    db.close()
    throw error
  }
}

function deviceStore(db) {
  // Pairing codes are short-lived and human-entered. Stretch their digests
  // only on issuance and rate-limited pairing. Normal authorizations use the
  // digest of a random 256-bit bearer token.
  const { salt } = db.prepare('SELECT salt FROM settings WHERE id=1').get()
  const codeDigest = code => scryptSync(code, salt, 32)
  const check = db.prepare('SELECT id FROM devices WHERE token=? AND revoked IS NULL')
  const active = db.prepare('SELECT 1 FROM devices WHERE id=? AND paired IS NOT NULL AND revoked IS NULL')
  const dropOld = db.prepare('DELETE FROM misses WHERE at <= ?')
  const counts = db.prepare('SELECT count(*) AS total, count(*) FILTER (WHERE peer=?) AS local FROM misses')
  const miss = db.prepare('INSERT INTO misses VALUES (?, ?)')
  const claim = db.prepare(`
    UPDATE devices SET token=?, paired=coalesce(paired, ?)
    WHERE code=? AND expires>? AND revoked IS NULL
      AND (token=? OR (token IS NULL AND NOT EXISTS (SELECT 1 FROM devices WHERE token=?)))
  `)

  function issue(label = 'Reader', ttlHours = 24) {
    if (typeof label !== 'string' || !label.trim() || label.length > 64 ||
        /[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/u.test(label)) throw new Error('Invalid device label')
    if (!Number.isInteger(ttlHours) || ttlHours < 1 || ttlHours > 168) throw new Error('Invalid lifetime')
    const now = Date.now()
    const expires = now + ttlHours * HOUR
    const code = String(randomInt(1e12)).padStart(12, '0')
    const { lastInsertRowid: id } = db.prepare(
      'INSERT INTO devices (label, issued, expires, code) VALUES (?, ?, ?, ?)'
    ).run(label.trim(), now, expires, codeDigest(code))
    return { id, label: label.trim(), code, expiresAt: iso(expires) }
  }

  function pair(code, token, ip) {
    const peer = digest(ip || 'unknown')
    // Serialize admission and claim across service restarts and concurrent
    // processes. A lost response may only be retried with the original token.
    db.exec('BEGIN IMMEDIATE')
    try {
      const now = Date.now()
      dropOld.run(now - WINDOW)
      const { total, local } = counts.get(peer)
      let status = 'limited'
      if (total < 60 && local < 6) {
        const key = validToken(token) && digest(token)
        const valid = key && typeof code === 'string' && /^\d{12}$/.test(code)
        const paired = valid && claim.run(key, now, codeDigest(code), now, key, key).changes === 1
        if (!paired) miss.run(peer, now)
        status = paired ? 'ok' : 'invalid'
      }
      db.exec('COMMIT')
      return status
    } catch (error) {
      db.exec('ROLLBACK')
      throw error
    }
  }

  function list() {
    const rows = db.prepare('SELECT id,label,issued,expires,paired,revoked FROM devices ORDER BY id').all()
    const now = Date.now()
    return rows.map(({ id, label, issued, expires, paired, revoked }) => ({
      id, label, issuedAt: iso(issued), expiresAt: iso(expires), pairedAt: iso(paired), revokedAt: iso(revoked),
      status: revoked !== null ? 'revoked' : paired !== null ? 'paired' : now >= expires ? 'expired' : 'pending',
    }))
  }

  const deviceId = token => validToken(token) ? check.get(digest(token))?.id ?? null : null
  return {
    issue, pair, list,
    authorized: token => deviceId(token) !== null,
    deviceId,
    active: id => Number.isSafeInteger(id) && !!active.get(id),
    revoke: id => Number.isSafeInteger(id) && db.prepare(
      'UPDATE devices SET revoked=? WHERE id=? AND revoked IS NULL'
    ).run(Date.now(), id).changes === 1,
    revokeToken: token => validToken(token) && db.prepare(
      'UPDATE devices SET revoked=? WHERE token=? AND revoked IS NULL'
    ).run(Date.now(), digest(token)).changes === 1,
    close: () => db.close(),
  }
}
