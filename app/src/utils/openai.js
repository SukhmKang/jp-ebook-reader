const API_BASE_URL = (
  import.meta.env?.VITE_READER_API_URL ||
  (import.meta.env?.DEV ? 'http://localhost:8787' : 'https://api.sknitterinstance.com/reader')
).replace(/\/+$/, '')

// The reader API emits one JSON object per SSE data line. The network can
// split a line anywhere, including in the middle of a Japanese character.
async function readExplanation(reader, onChunk) {
  const decoder = new TextDecoder()
  let buffer = ''
  let hasText = false

  while (true) {
    const { done, value } = await reader.read()
    buffer += decoder.decode(value, { stream: !done })
    const lines = buffer.split(/\r?\n/)
    if (!done) buffer = lines.pop()
    for (const line of lines) {
      if (!line.startsWith('data:')) continue
      let event
      try {
        event = JSON.parse(line.slice(5))
      } catch {
        throw new Error('Invalid explanation response. Please try again.')
      }
      if (event.type === 'response.output_text.delta' && typeof event.delta === 'string') {
        if (event.delta.trim()) hasText = true
        onChunk(event.delta)
      } else if (event.type === 'response.completed') {
        if (!hasText) throw new Error('No explanation returned. Please try again.')
        return
      } else if (['error', 'response.failed', 'response.incomplete'].includes(event.type)) {
        throw new Error('Explanation failed. Please try again.')
      }
    }
    if (done) throw new Error('Explanation interrupted. Please try again.')
  }
}

async function streamExplanation(body, onChunk, signal) {
  if (signal?.aborted) throw signal.reason
  const controller = new AbortController()
  const abort = () => controller.abort()
  signal?.addEventListener('abort', abort, { once: true })
  const timeout = setTimeout(abort, body.imageData ? 40_000 : 25_000)
  try {
    const response = await fetch(`${API_BASE_URL}/api/explain`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: controller.signal,
    })
    if (response.status === 429) throw new Error('Too many explanations requested. Please try again later.')
    if (!response.ok) throw new Error(`Explanation unavailable (${response.status}). Please try again.`)
    if (!response.body) throw new Error('No explanation returned. Please try again.')
    await readExplanation(response.body.getReader(), onChunk)
  } catch (error) {
    if (controller.signal.aborted && !signal?.aborted) {
      throw new Error('Explanation timed out. Please try again.')
    }
    throw error
  } finally {
    clearTimeout(timeout)
    signal?.removeEventListener('abort', abort)
    // A completed or failed event can arrive before the connection closes.
    controller.abort()
  }
}

export function explainInJapanese(paraText, pageContext, onChunk, userPrompt = '', storyContext = '', signal) {
  // Normally the visible page already appears in the recent story. Keep the
  // full selected passage even when a long page falls outside this window.
  const recent = Array.from(storyContext || '').slice(-3000).join('')
  const page = pageContext && !recent.includes(pageContext) ? pageContext : ''
  return streamExplanation({ paraText, pageContext: page, userPrompt, storyContext: recent }, onChunk, signal)
}

export function explainImageInJapanese(imageData, onChunk, userPrompt = '', storyContext = '', signal) {
  return streamExplanation({ imageData, userPrompt, storyContext }, onChunk, signal)
}
