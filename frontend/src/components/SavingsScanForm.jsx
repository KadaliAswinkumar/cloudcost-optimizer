import { useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight, CheckCircle2, FileUp, Loader2, Lock, Sparkles, X } from 'lucide-react'
import { api } from '../api/client'
import { formatApiError } from '../utils/apiError'
import { formatMoney } from '../utils/money'
import { CLOUDS, SAMPLE_BILL_URL, SPEND_BANDS } from '../utils/savings'

const inputClass =
  'w-full bg-slate-950/70 border border-slate-700 rounded-lg px-3 py-2.5 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-primary-500'

const EMPTY = { name: '', email: '', company: '', phone: '', monthly_spend_band: '', message: '', website: '' }

export default function SavingsScanForm() {
  const [fields, setFields] = useState(EMPTY)
  const [clouds, setClouds] = useState(['aws'])
  const [file, setFile] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState(null)
  const fileInput = useRef(null)

  const set = (key) => (e) => setFields((f) => ({ ...f, [key]: e.target.value }))
  const toggleCloud = (value) =>
    setClouds((list) => (list.includes(value) ? list.filter((c) => c !== value) : [...list, value]))

  const attachSample = async () => {
    setError('')
    try {
      const res = await fetch(SAMPLE_BILL_URL)
      if (!res.ok) throw new Error('Sample file could not be downloaded.')
      setFile(new File([await res.blob()], 'focus-sample.csv', { type: 'text/csv' }))
    } catch (e) {
      setError(e.message)
    }
  }

  const submit = async (e) => {
    e.preventDefault()
    if (!fields.monthly_spend_band) {
      setError('Choose your monthly cloud spend.')
      return
    }
    setBusy(true)
    setError('')
    try {
      const { data } = await api.savings.requestScan({ ...fields, clouds: clouds.join(',') }, file)
      setResult(data)
    } catch (err) {
      setError(formatApiError(err))
    } finally {
      setBusy(false)
    }
  }

  if (result) {
    const report = result.report
    return (
      <div className="glass-card p-8 text-center space-y-4" role="status">
        <CheckCircle2 className="w-12 h-12 text-emerald-400 mx-auto" />
        {report ? (
          <>
            <p className="text-slate-300">We found</p>
            <p className="text-4xl font-bold text-emerald-300">
              {formatMoney(report.monthly_savings, report.currency)}
              <span className="text-lg text-slate-400 font-medium"> / month</span>
            </p>
            <p className="text-slate-400">
              in potential savings on {formatMoney(report.monthly_spend, report.currency)}/month of cloud spend.
            </p>
            <Link
              to={`/report/${report.token}`}
              className="inline-flex items-center gap-2 px-6 py-3 rounded-xl bg-gradient-to-r from-emerald-500 to-cyan-500 text-white font-semibold"
            >
              View your savings report
              <ArrowRight className="w-4 h-4" />
            </Link>
          </>
        ) : (
          <h3 className="text-2xl font-semibold text-white">Request received</h3>
        )}
        <p className="text-sm text-slate-400 max-w-xl mx-auto">{result.message}</p>
      </div>
    )
  }

  return (
    <form onSubmit={submit} className="glass-card p-6 md:p-8 space-y-4 text-left">
      <div className="grid sm:grid-cols-2 gap-4">
        <label className="space-y-1">
          <span className="text-xs text-slate-400">Your name</span>
          <input required minLength={2} maxLength={120} value={fields.name} onChange={set('name')} className={inputClass} autoComplete="name" />
        </label>
        <label className="space-y-1">
          <span className="text-xs text-slate-400">Work email</span>
          <input required type="email" maxLength={254} value={fields.email} onChange={set('email')} className={inputClass} autoComplete="email" />
        </label>
        <label className="space-y-1">
          <span className="text-xs text-slate-400">Company</span>
          <input required minLength={2} maxLength={200} value={fields.company} onChange={set('company')} className={inputClass} autoComplete="organization" />
        </label>
        <label className="space-y-1">
          <span className="text-xs text-slate-400">Phone (optional)</span>
          <input type="tel" maxLength={32} value={fields.phone} onChange={set('phone')} className={inputClass} autoComplete="tel" />
        </label>
      </div>

      <label className="block space-y-1">
        <span className="text-xs text-slate-400">Monthly cloud spend</span>
        <select required value={fields.monthly_spend_band} onChange={set('monthly_spend_band')} className={inputClass}>
          <option value="">Select a range</option>
          {SPEND_BANDS.map((b) => (
            <option key={b.value} value={b.value}>{b.label}</option>
          ))}
        </select>
      </label>

      <fieldset className="space-y-1">
        <legend className="text-xs text-slate-400 mb-1">Clouds you use</legend>
        <div className="flex flex-wrap gap-2">
          {CLOUDS.map((c) => (
            <label
              key={c.value}
              className={`px-3 py-1.5 rounded-lg border text-sm cursor-pointer select-none ${
                clouds.includes(c.value)
                  ? 'border-primary-500 bg-primary-500/15 text-white'
                  : 'border-slate-700 text-slate-400 hover:text-white'
              }`}
            >
              <input type="checkbox" className="sr-only" checked={clouds.includes(c.value)} onChange={() => toggleCloud(c.value)} />
              {c.label}
            </label>
          ))}
        </div>
      </fieldset>

      <div className="rounded-lg border border-dashed border-slate-700 p-4 space-y-2">
        <p className="text-sm text-white font-medium">Want results now? Attach a billing export (optional)</p>
        <p className="text-xs text-slate-400">
          AWS Cost and Usage Report or any FOCUS CSV (.csv, .csv.gz or .zip, up to 50 MB). Without a file we email you
          within 24 hours with read-only export steps.
        </p>
        {file ? (
          <div className="flex items-center gap-2 text-sm text-emerald-300">
            <FileUp className="w-4 h-4" />
            <span className="truncate">{file.name}</span>
            <button type="button" onClick={() => setFile(null)} className="text-slate-400 hover:text-white" aria-label="Remove file">
              <X className="w-4 h-4" />
            </button>
          </div>
        ) : (
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => fileInput.current?.click()}
              className="inline-flex items-center gap-2 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-sm text-white"
            >
              <FileUp className="w-4 h-4" /> Choose file
            </button>
            <button
              type="button"
              onClick={attachSample}
              className="inline-flex items-center gap-2 px-3 py-1.5 rounded-lg border border-slate-700 hover:border-slate-500 text-sm text-slate-300"
            >
              <Sparkles className="w-4 h-4" /> Use a sample bill
            </button>
          </div>
        )}
        <input
          ref={fileInput}
          type="file"
          accept=".csv,.gz,.zip"
          className="hidden"
          onChange={(e) => {
            setFile(e.target.files?.[0] || null)
            e.target.value = ''
          }}
        />
      </div>

      <label className="block space-y-1">
        <span className="text-xs text-slate-400">Anything we should know? (optional)</span>
        <textarea rows={2} maxLength={2000} value={fields.message} onChange={set('message')} className={inputClass} />
      </label>

      {/* Honeypot: hidden from people, filled by bots. */}
      <input
        type="text"
        name="website"
        tabIndex={-1}
        autoComplete="off"
        value={fields.website}
        onChange={set('website')}
        className="hidden"
        aria-hidden="true"
      />

      {error && (
        <p role="alert" className="text-sm text-red-300 border border-red-500/40 bg-red-500/10 rounded-lg px-3 py-2">
          {error}
        </p>
      )}

      <button
        type="submit"
        disabled={busy}
        className="w-full inline-flex items-center justify-center gap-2 px-6 py-3.5 rounded-xl bg-gradient-to-r from-emerald-500 to-cyan-500 hover:from-emerald-600 hover:to-cyan-600 disabled:opacity-60 text-white font-semibold"
      >
        {busy ? <Loader2 className="w-5 h-5 animate-spin" /> : <Sparkles className="w-5 h-5" />}
        {busy ? (file ? 'Analysing your bill…' : 'Sending…') : 'Get my free savings scan'}
      </button>
      <p className="flex items-center justify-center gap-1.5 text-xs text-slate-500">
        <Lock className="w-3.5 h-3.5" /> Billing data is used only to build your report. No cloud access needed.
      </p>
    </form>
  )
}
