// Each unit is a prose paragraph or a whole manga bubble in reading order.
// A partial paragraph next to the selection counts as the nearest unit.
// Keep the original 3,000-character lookback, without repeating nearby text.
function neighborCount(nearestFirst, manga) {
  if (!manga) return 3
  // Three interjections can end before the first meaningful reply. Allow
  // a short exchange to continue for at most three more bubbles.
  let characters = 0
  for (const [i, bubble] of nearestFirst.slice(0, 6).entries()) {
    characters += bubble.match(/[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]/gu)?.length ?? 0
    if (i >= 2 && characters >= 28) return i + 1
  }
  return 6
}

export function explanationContext(before, after, manga = false) {
  const previous = before.map(text => text.trim()).filter(Boolean)
  const history = Array.from(previous.join('\n').slice(-6000)).slice(-3000)
  const count = neighborCount(previous.slice(-6).reverse(), manga)
  const nearby = Array.from(previous.slice(-count).join('\n').slice(-1800)).slice(-900)
  const later = after.map(text => text.trim()).filter(Boolean)
  const next = later.slice(0, neighborCount(later, manga))
  return {
    storyContext: history.slice(0, history.length - nearby.length).join('').trim(),
    precedingContext: nearby.join('').trim(),
    followingContext: Array.from(next.join('\n').slice(0, 1600)).slice(0, 800).join('').trim(),
  }
}
