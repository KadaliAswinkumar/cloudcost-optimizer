const SYMBOLS = { USD: '$', INR: '₹', EUR: '€', GBP: '£', SGD: 'S$', AUD: 'A$', JPY: '¥' }

/** Compact money label; INR uses lakh (L) and crore (Cr). */
export function formatMoney(n, currency = 'USD') {
  if (n == null || Number.isNaN(Number(n))) return '—'
  const value = Number(n)
  const sign = value < 0 ? '-' : ''
  const abs = Math.abs(value)
  const symbol = SYMBOLS[currency] ?? `${currency} `
  if (currency === 'INR') {
    if (abs >= 1e7) return `${sign}${symbol}${(abs / 1e7).toFixed(2)} Cr`
    if (abs >= 1e5) return `${sign}${symbol}${(abs / 1e5).toFixed(2)} L`
    return `${sign}${symbol}${abs.toLocaleString('en-IN', { maximumFractionDigits: 0 })}`
  }
  if (abs >= 1e6) return `${sign}${symbol}${(abs / 1e6).toFixed(2)}M`
  if (abs >= 1e3) return `${sign}${symbol}${(abs / 1e3).toFixed(2)}K`
  return `${sign}${symbol}${abs.toFixed(2)}`
}
