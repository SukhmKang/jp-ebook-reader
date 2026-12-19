import { useEffect, useState } from 'react'
import { startTrialSync } from './utils/trial'
import Library from './components/Library'
import Reader from './components/Reader'

export default function App() {
  const [activeBook, setActiveBook] = useState(null)
  useEffect(startTrialSync, [])

  if (activeBook) {
    return <Reader book={activeBook} onBack={() => setActiveBook(null)} />
  }

  return <Library onOpenBook={setActiveBook} />
}
