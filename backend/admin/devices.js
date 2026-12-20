// Run as the reader service account. Only "issue" prints a secret, once,
// to the invoking administrator. Do not pipe its output into service logs.
import { isAbsolute } from 'node:path'
import { openDeviceStore } from '../src/devices.js'

const usage = 'Usage: devices.js issue [label] [--ttl-hours 1..168] | list | revoke <id>'

function main([action, ...args]) {
  const path = process.env.READER_DEVICE_DB
  if (!path || !isAbsolute(path)) throw new Error('Set READER_DEVICE_DB to an absolute path.')
  const store = openDeviceStore(path)
  try {
    if (action === 'list' && !args.length) return store.list()
    if (action === 'revoke' && args.length === 1 && /^[1-9]\d*$/.test(args[0])) {
      const id = Number(args[0])
      if (!store.revoke(id)) throw new Error('Unknown or already revoked device ID.')
      return { id, status: 'revoked' }
    }
    if (action === 'issue') {
      const label = args[0]?.startsWith('-') ? undefined : args.shift()
      if (!args.length) return store.issue(label)
      if (args.length === 2 && args[0] === '--ttl-hours' && /^\d+$/.test(args[1])) {
        return store.issue(label, Number(args[1]))
      }
    }
    throw new Error(usage)
  } finally {
    store.close()
  }
}

try {
  process.stdout.write(JSON.stringify(main(process.argv.slice(2))) + '\n')
} catch (error) {
  console.error(error.message)
  process.exitCode = 1
}
