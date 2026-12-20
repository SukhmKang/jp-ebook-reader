// Keep the reader's Responses-event protocol independent of the inference route.
const CHAT = 'https://openrouter.ai/api/v1/chat/completions'
const RESPONSES = 'https://api.openai.com/v1/responses'

export function routes(image, env = process.env, passage = {}) {
  if (env.EXPLAIN_PROVIDER !== 'openrouter') {
    return env.OPENAI_API_KEY ? [{
      url: RESPONSES, key: env.OPENAI_API_KEY, model: env.OPENAI_MODEL || 'gpt-5.6-terra',
      firstMs: 12000,
    }] : []
  }
  const key = env.OPENROUTER_API_KEY
  if (!key) return []
  // In short turns and questions with a reply, Luna sometimes answered
  // the question instead of explaining it. Keep the same first-token
  // deadline and reverse the two existing text routes for these cases.
  const dialogue = !image && !env.READER_TEXT_MODEL && passage.focus && passage.followingContext &&
    (Array.from(passage.paraText).length <= 24 || /[?？]/u.test(passage.paraText))
  const luna = 'openai/gpt-6-luna'
  const terra = 'openai/gpt-6.1-terra'
  const primary = {
    model: image ? env.READER_IMAGE_MODEL || 'openai/gpt-6.2-sol' : env.READER_TEXT_MODEL || (dialogue ? terra : luna),
    firstMs: image ? 6500 : 2500,
  }
  const fallback = { model: dialogue ? luna : terra, firstMs: image ? 11000 : 5500 }
  return [primary, fallback].filter((r, i) => !i || r.model !== primary.model)
    .map(r => ({ url: CHAT, key, ...r }))
}

function payload(route, instructions, input) {
  const common = { model: route.model, stream: true }
  if (route.url === RESPONSES) {
    return { ...common, instructions, input, max_output_tokens: 512, reasoning: { effort: 'low' } }
  }
  const content = typeof input === 'string' ? input : input[0].content.map(part =>
    part.type === 'input_image'
      ? { type: 'image_url', image_url: { url: part.image_url, detail: part.detail } }
      : { type: 'text', text: part.text })
  return {
    ...common, max_tokens: typeof input === 'string' ? 650 : 1200, provider: { sort: 'latency' },
    reasoning: { effort: 'minimal', exclude: true },
    messages: [{ role: 'system', content: instructions }, { role: 'user', content }],
  }
}

async function* events(body) {
  const decoder = new TextDecoder()
  let buffer = ''
  for await (const bytes of body) {
    buffer += decoder.decode(bytes, { stream: true })
    const lines = buffer.split('\n')
    buffer = lines.pop()
    for (const line of lines) {
      if (!line.startsWith('data:')) continue
      const value = line.slice(5).trim()
      if (value && value !== '[DONE]') yield JSON.parse(value)
    }
    if (buffer.length > 256 * 1024) throw new Error('Oversized SSE line')
  }
}

function send(res, event) {
  res.write('data: ' + JSON.stringify(event) + '\n\n')
}

export async function streamAnswer(res, origin, instructions, input, providers) {
  const start = performance.now()
  // Never splice answers from two models. The deadline covers the first
  // visible text, since providers can open a stream and only send keepalives.
  for (const provider of providers) {
    if (res.destroyed) return
    const controller = new AbortController()
    const cancel = () => controller.abort()
    res.once('close', cancel)
    let timer = setTimeout(cancel, provider.firstMs)
    try {
      const upstream = await fetch(provider.url, {
        method: 'POST', signal: controller.signal,
        headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + provider.key },
        body: JSON.stringify(payload(provider, instructions, input)),
      })
      if (!upstream.ok || !upstream.body) throw new Error('Upstream unavailable')
      for await (const event of events(upstream.body)) {
        const choice = event.choices?.[0]
        if (event.error || ['error', 'response.failed', 'response.incomplete'].includes(event.type) ||
            (choice?.finish_reason && choice.finish_reason !== 'stop')) {
          throw new Error('Unsuccessful stream')
        }
        const delta = event.type === 'response.output_text.delta' ? event.delta : choice?.delta?.content
        if (typeof delta === 'string' && (res.headersSent || delta.trim())) {
          if (!res.headersSent) {
            clearTimeout(timer)
            timer = setTimeout(cancel, 12000)
            res.writeHead(200, {
              'Access-Control-Allow-Origin': origin,
              'Content-Type': 'text/event-stream; charset=utf-8',
              'Server-Timing': 'inference;dur=' + Math.round(performance.now() - start),
              'Cache-Control': 'no-store, no-transform', Vary: 'Origin',
            })
          }
          send(res, { type: 'response.output_text.delta', delta })
        }
        if (choice?.finish_reason === 'stop' || event.type === 'response.completed') {
          if (!res.headersSent) throw new Error('Empty answer')
          send(res, { type: 'response.completed' })
          res.end()
          return
        }
      }
      throw new Error('Incomplete answer')
    } catch {
      if (res.destroyed) return
      if (res.headersSent) {
        send(res, { type: 'error', error: { message: 'Explanation interrupted' } })
        res.end()
        return
      }
    } finally {
      clearTimeout(timer)
      res.off('close', cancel)
      cancel()
    }
  }
  if (!res.destroyed) throw new Error('No provider answered')
}
