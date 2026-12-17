import { useRef } from 'react'

// A Pencil contact can end without Safari synthesizing a click. Handle only
// pen taps here. Keep native button activation for touch, mouse and keyboard.
export default function PenButton({ onPress, disabled, className, ...props }) {
  const pen = useRef(null)

  function start(event) {
    pen.current = null
    if (disabled || event.pointerType !== 'pen' || !event.isPrimary || event.button !== 0) return
    event.preventDefault()
    pen.current = { id: event.pointerId, x: event.clientX, y: event.clientY }
  }

  function move(event) {
    const tap = pen.current
    if (tap?.id !== event.pointerId) return
    if (Math.hypot(event.clientX - tap.x, event.clientY - tap.y) > 10) tap.cancelled = true
  }

  function finish(event) {
    const tap = pen.current
    if (tap?.id !== event.pointerId) return
    move(event)
    // Retain this until the compatibility click or the next pointer contact,
    // even if the request finishes before the browser sends its click.
    pen.current = { handled: true }
    if (disabled || tap.cancelled || event.type === 'pointercancel') return
    const { left, right, top, bottom } = event.currentTarget.getBoundingClientRect()
    const { clientX: x, clientY: y } = event
    if (x >= left && x < right && y >= top && y < bottom) onPress()
  }

  function click(event) {
    const handled = pen.current?.handled
    pen.current = null
    if (handled && (event.detail || event.nativeEvent.pointerType)) return
    if (!disabled) onPress()
  }

  return (
    <button
      {...props}
      type="button"
      disabled={disabled}
      className={`min-h-11 touch-manipulation select-none ${className}`}
      onPointerDown={start}
      onPointerMove={move}
      onPointerUp={finish}
      onPointerCancel={finish}
      onClick={click}
    />
  )
}
