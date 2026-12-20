import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { chmodSync, mkdtempSync, readFileSync, rmSync, statSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { openDeviceStore } from '../src/devices.js'

const cli = fileURLToPath(new URL('../admin/devices.js', import.meta.url))
const token = () => randomBytes(32).toString('hex')
const ip = '192.0.2.1'

function database(t) {
  const dir = mkdtempSync(join(tmpdir(), 'reader-devices-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))
  return join(dir, 'private', 'devices.sqlite')
}

function store(t, path = ':memory:') {
  const db = openDeviceStore(path)
  t.after(() => db.close())
  return db
}

test('one code claims one token, retry survives restart, revocation invalidates retries and authorizations', t => {
  const path = database(t)
  const key = token()
  const original = openDeviceStore(path)
  const invite = original.issue('iPad')
  assert.match(invite.code, /^[0-9]{12}$/)
  assert.equal(original.list()[0].status, 'pending')
  assert.equal(original.authorized(key), false)
  assert.equal(original.pair(invite.code, key, ip), 'ok')
  const pairedAt = original.list()[0].pairedAt
  original.close()
  assert.equal(statSync(path).mode & 0o777, 0o600)
  const data = readFileSync(path)
  for (const secret of [invite.code, key, ip]) assert.ok(!data.includes(secret))

  const db = store(t, path)
  assert.equal(db.authorized(key), true)
  assert.equal(db.pair(invite.code, key, '192.0.2.2'), 'ok')
  assert.equal(db.pair(invite.code, token(), ip), 'invalid')
  assert.equal(db.list()[0].pairedAt, pairedAt)
  assert.equal(db.list()[0].status, 'paired')
  const second = db.issue('Mac')
  assert.equal(db.pair(second.code, key, ip), 'invalid')
  assert.equal(db.revoke(invite.id), true)
  assert.equal(db.authorized(key), false)
  assert.equal(db.pair(invite.code, key, ip), 'invalid')
  assert.equal(db.pair(second.code, key, ip), 'invalid')
  assert.equal(db.pair(invite.code, token(), ip), 'invalid')
  assert.equal(db.list()[0].status, 'revoked')
  assert.equal(db.pair(second.code, token(), ip), 'ok')
  assert.equal(db.revoke(invite.id), false)
})

test('a code expires at its deadline, while paired devices remain authorized until revoked', t => {
  const db = store(t)
  let now = Date.parse('2026-10-18T03:00:00Z')
  t.mock.method(Date, 'now', () => now)
  const a = db.issue('pending', 1)
  const b = db.issue('tablet', 1)
  const c = db.issue('mac')
  const first = token()
  const second = token()
  assert.equal(c.expiresAt, '2026-10-19T03:00:00.000Z')
  now += 3599999
  assert.equal(db.pair(b.code, first, ip), 'ok')
  now++
  assert.equal(db.pair(a.code, token(), ip), 'invalid')
  assert.equal(db.pair(b.code, first, ip), 'invalid')
  assert.equal(db.pair(c.code, second, ip), 'ok')
  now += 365 * 86400000
  assert.deepEqual(db.list().map(row => row.status), ['expired', 'paired', 'paired'])
  assert.equal(db.authorized(first), true)
  assert.equal(db.revokeToken(first), true)
  assert.equal(db.revokeToken(first), false)
  assert.equal(db.authorized(first), false)
  assert.equal(db.authorized(second), true)
})

test('outstanding grants require a live device ID on every check, including after separate CLI revocation', t => {
  const path = database(t)
  const api = store(t, path)
  const admin = store(t, path)
  const a = admin.issue('iPad')
  const b = admin.issue('Mac')
  const key = token()
  assert.equal(api.deviceId(key), null)
  assert.equal(api.deviceId(null), null)
  assert.equal(api.active(a.id), false)
  assert.equal(api.active(null), false)
  assert.equal(api.active(999), false)
  assert.equal(api.pair(a.code, key, ip), 'ok')
  assert.equal(api.pair(b.code, token(), ip), 'ok')
  const granted = api.deviceId(key)
  assert.equal(granted, a.id)
  assert.equal(api.active(granted), true)
  assert.equal(api.active(String(granted)), false)
  assert.equal(admin.revoke(a.id), true)
  assert.equal(api.deviceId(key), null)
  assert.equal(api.active(granted), false)
  assert.equal(api.active(b.id), true)
})

test('rate limits per IP and globally persist across restart and expire on a rolling window', t => {
  const path = database(t)
  const first = openDeviceStore(path)
  let now = Date.now()
  t.mock.method(Date, 'now', () => now)
  const trusted = token()
  assert.equal(first.pair(first.issue().code, trusted, ip), 'ok')
  const { code } = first.issue()
  const wrong = code === '000000000000' ? '111111111111' : '000000000000'
  for (let i = 0; i < 6; i++) assert.equal(first.pair(wrong, token(), ip), 'invalid')
  first.close()
  const db = store(t, path)
  assert.equal(db.pair(code, token(), ip), 'limited')
  for (let i = 0; i < 54; i++) assert.equal(db.pair('bad', token(), '192.0.2.' + (i + 2)), 'invalid')
  now += 599999
  assert.equal(db.pair(code, token(), '192.0.2.100'), 'limited')
  assert.equal(db.authorized(trusted), true)
  now++
  assert.equal(db.pair(code, token(), ip), 'ok')
})

test('malformed credentials, labels and lifetimes fail without consuming a code', t => {
  const db = store(t)
  const { code } = db.issue()
  for (const key of [null, 1, {}, [], '', 'ab', 'A'.repeat(64), token() + '\n', token() + 'a']) {
    assert.equal(db.authorized(key), false)
    assert.equal(db.revokeToken(key), false)
    assert.equal(db.pair(code, key, token()), 'invalid')
  }
  for (const input of [null, Number(code), [code], {}, code.slice(1), code + '\n']) {
    assert.equal(db.pair(input, token(), token()), 'invalid')
  }
  for (const label of ['', '   ', 'a\nb', 'a'.repeat(65), 'a\u202eb']) assert.throws(() => db.issue(label))
  for (const hours of [0, '1', 1.5, 169, Infinity]) assert.throws(() => db.issue('tablet', hours))
  assert.equal(db.pair(code, token(), ip), 'ok')
})

test('device database rejects unsafe permissions, symlinks and relative paths', t => {
  const path = database(t)
  openDeviceStore(path).close()
  chmodSync(path, 0o644)
  assert.throws(() => openDeviceStore(path), /private/)
  const other = path + '.other'
  writeFileSync(other, 'untouched', { mode: 0o600 })
  symlinkSync(other, path + '.link')
  assert.throws(() => openDeviceStore(path + '.link'))
  assert.equal(readFileSync(other, 'utf8'), 'untouched')
  assert.throws(() => openDeviceStore('relative.db'))
})

test('two service processes cannot redeem the same code with different tokens', async t => {
  const path = database(t)
  const db = store(t, path)
  const { code } = db.issue()
  const keys = [token(), token()]
  const module = new URL('../src/devices.js', import.meta.url).href
  const results = await Promise.all(keys.map(key => new Promise((resolve, reject) => {
    const child = spawn(process.execPath, ['--input-type=module', '-e', `
      import {openDeviceStore} from ${JSON.stringify(module)}
      const db = openDeviceStore(process.env.DB)
      process.stdout.write(db.pair(process.env.CODE, process.env.KEY, '192.0.2.2'))
      db.close()
    `], { env: { DB: path, CODE: code, KEY: key } })
    let output = ''
    child.stdout.on('data', chunk => { output += chunk })
    child.on('error', reject)
    child.on('close', status => status ? reject(new Error('Pairing process failed')) : resolve(output))
  })))
  assert.deepEqual(results.toSorted(), ['invalid', 'ok'])
  assert.deepEqual(keys.map(db.authorized), results.map(result => result === 'ok'))
})

test('local CLI prints code only on issuance and can cancel pending codes or revoke a paired device', t => {
  const path = database(t)
  function command(args, status = 0) {
    const result = spawnSync(process.execPath, [cli, ...args], {
      env: { READER_DEVICE_DB: path }, encoding: 'utf8',
    })
    assert.equal(result.status, status)
    if (status) return assert.equal(result.stdout, '')
    return JSON.parse(result.stdout)
  }
  command(['issue', '--ttl-hours', '0'], 1)
  command(['revoke', '0'], 1)
  const a = command(['issue', 'My iPad', '--ttl-hours', '1'])
  const b = command(['issue'])
  const db = store(t, path)
  assert.equal(db.pair(a.code, token(), ip), 'ok')
  const list = command(['list'])
  assert.equal(list[0].label, 'My iPad')
  assert.deepEqual(list.map(row => row.status), ['paired', 'pending'])
  assert.equal(Date.parse(list[0].expiresAt) - Date.parse(list[0].issuedAt), 3600000)
  assert.doesNotMatch(JSON.stringify(list), /code|token|digest/)
  for (const { id } of [a, b]) assert.deepEqual(command(['revoke', String(id)]), { id, status: 'revoked' })
  assert.equal(db.pair(b.code, token(), ip), 'invalid')
  assert.deepEqual(db.list().map(row => row.status), ['revoked', 'revoked'])
})
