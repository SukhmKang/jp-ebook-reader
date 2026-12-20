export const API_BASE_URL = (
  import.meta.env?.VITE_READER_API_URL ||
  (import.meta.env?.DEV ? 'http://localhost:8787' : 'https://api.sknitterinstance.com/reader')
).replace(/\/+$/, '')
