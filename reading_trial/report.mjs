// Read a private export on stdin, replay the same rules as the iPad, and
// never print the underlying Anki profile or device credentials.
import { readFileSync } from 'node:fs'
import { trialReport } from '../app/src/utils/trialReport.js'

const data = JSON.parse(readFileSync(0, 'utf8'))
if (process.argv[2]) data.profile = JSON.parse(readFileSync(process.argv[2], 'utf8'))
const report = trialReport(data)
const reasons = {}
for (const word of report.words) reasons[word.reason] = (reasons[word.reason] ?? 0) + 1
console.log(JSON.stringify({
  pairedAt: data.startedAt,
  reasons,
  ...report,
}, null, 2))
