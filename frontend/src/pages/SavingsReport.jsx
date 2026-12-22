import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Cloud,
  Copy,
  Info,
  Lightbulb,
  Loader2,
  Printer,
  ShieldCheck,
  TrendingUp,
} from 'lucide-react'
import { api } from '../api/client'
import { formatApiError } from '../utils/apiError'
import { formatMoney } from '../utils/money'

const CONFIDENCE_STYLES = {
  high: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  medium: 'bg-amber-50 text-amber-700 border-amber-200',
  low: 'bg-slate-100 text-slate-600 border-slate-200',
}

function formatDate(iso) {
  if (!iso) return ''
  return new Date(`${iso.slice(0, 10)}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })
}

function Breakdown({ title, items, currency, total }) {
  if (!items?.length) return null
  return (
    <div className="rounded-xl border border-slate-200 p-5 break-inside-avoid">
      <h3 className="text-sm font-semibold text-slate-900 mb-3">{title}</h3>
      <div className="space-y-2">
        {items.map((item) => {
          const pct = total ? Math.min(100, (item.monthly / total) * 100) : 0
          return (
            <div key={item.name}>
              <div className="flex justify-between text-sm">
                <span className="text-slate-700 truncate pr-2">{item.name}</span>
                <span className="text-slate-900 font-medium whitespace-nowrap">{formatMoney(item.monthly, currency)}</span>
              </div>
              <div className="h-1.5 bg-slate-100 rounded-full mt-1">
                <div className="h-1.5 rounded-full bg-indigo-500" style={{ width: `${pct}%` }} />
              </div>
            </div>
          )
        })}
      </div>
    </div>
  )
}

export default function SavingsReport() {
  const { token } = useParams()
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [copyState, setCopyState] = useState('')

  useEffect(() => {
    api.savings
      .getReport(token)
      .then(({ data: res }) => setData(res))
      .catch((e) => setError(e?.response?.status === 404 ? 'This report link is invalid or has been removed.' : formatApiError(e)))
  }, [token])

  useEffect(() => {
    if (data?.report?.company) document.title = `Cloud savings report · ${data.report.company}`
  }, [data])

  const copyLink = async () => {
    try {
      await navigator.clipboard.writeText(window.location.href)
      setCopyState('Copied')
    } catch {
      setCopyState('Copy failed, use the address bar')
    }
    setTimeout(() => setCopyState(''), 2500)
  }

  if (error) {
    return (
      <div className="min-h-screen bg-slate-50 flex items-center justify-center p-6">
        <div className="max-w-md text-center space-y-3">
          <AlertTriangle className="w-10 h-10 text-amber-500 mx-auto" />
          <p className="text-slate-800">{error}</p>
          <Link to="/" className="text-indigo-600 hover:underline">Go to the home page</Link>
        </div>
      </div>
    )
  }
  if (!data) {
    return (
      <div className="min-h-screen bg-slate-50 flex items-center justify-center">
        <Loader2 className="w-8 h-8 text-indigo-500 animate-spin" aria-label="Loading report" />
      </div>
    )
  }

  const r = data.report
  const cur = r.currency
  const money = (n) => formatMoney(n, cur)
  const spend = r.spend.monthly_run_rate

  return (
    <div className="min-h-screen bg-slate-100 print:bg-white text-slate-900">
      <div className="max-w-5xl mx-auto px-4 py-8 print:p-0 space-y-6">
        <div className="flex items-center justify-between print:hidden">
          <Link to="/" className="flex items-center gap-2 text-slate-700">
            <span className="w-8 h-8 rounded-lg bg-gradient-to-br from-purple-500 to-blue-500 flex items-center justify-center">
              <Cloud className="w-5 h-5 text-white" />
            </span>
            <span className="font-semibold">CloudCost Optimizer</span>
          </Link>
          <div className="flex gap-2">
            <button onClick={copyLink} className="inline-flex items-center gap-2 px-3 py-2 rounded-lg bg-white border border-slate-200 text-sm hover:bg-slate-50">
              <Copy className="w-4 h-4" /> {copyState || 'Copy link'}
            </button>
            <button onClick={() => window.print()} className="inline-flex items-center gap-2 px-3 py-2 rounded-lg bg-white border border-slate-200 text-sm hover:bg-slate-50">
              <Printer className="w-4 h-4" /> Print / PDF
            </button>
          </div>
        </div>

        <header className="bg-white rounded-2xl border border-slate-200 p-8 print:border-0 print:p-0">
          <p className="text-sm font-medium text-indigo-600">Cloud savings report</p>
          <h1 className="text-3xl font-bold mt-1">{r.company || 'Your company'}</h1>
          <p className="text-sm text-slate-500 mt-1">
            Billing data {formatDate(r.period.start)} to {formatDate(r.period.end)} · generated {formatDate(r.generated_at)}
          </p>

          <div className="grid sm:grid-cols-3 gap-4 mt-6">
            <div className="rounded-xl bg-emerald-50 border border-emerald-200 p-5">
              <p className="text-sm text-emerald-800">Potential savings</p>
              <p className="text-3xl font-bold text-emerald-700 mt-1">{money(r.savings.monthly)}<span className="text-base font-medium">/mo</span></p>
              <p className="text-xs text-emerald-800 mt-1">
                Range {money(r.savings.monthly_low)} – {money(r.savings.monthly_high)}
              </p>
            </div>
            <div className="rounded-xl bg-slate-50 border border-slate-200 p-5">
              <p className="text-sm text-slate-600">Per year</p>
              <p className="text-3xl font-bold mt-1">{money(r.savings.annual)}</p>
              <p className="text-xs text-slate-500 mt-1">{r.savings.pct_of_spend}% of your cloud bill</p>
            </div>
            <div className="rounded-xl bg-slate-50 border border-slate-200 p-5">
              <p className="text-sm text-slate-600">Current cloud spend</p>
              <p className="text-3xl font-bold mt-1">{money(spend)}<span className="text-base font-medium">/mo</span></p>
              <p className="text-xs text-slate-500 mt-1">{money(r.spend.annual_run_rate)} per year at this rate</p>
            </div>
          </div>
        </header>

        <section className="bg-white rounded-2xl border border-slate-200 p-8 print:border-0 print:p-0 space-y-4">
          <h2 className="text-xl font-semibold">Where the savings are</h2>
          {r.findings.length === 0 && (
            <p className="text-slate-600">No material savings found in this data. Your spend already looks well optimised.</p>
          )}
          {r.findings.map((f, i) => (
            <article key={f.id} className="rounded-xl border border-slate-200 p-5 break-inside-avoid">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="flex items-start gap-3">
                  <span className="w-7 h-7 shrink-0 rounded-full bg-indigo-600 text-white text-sm font-semibold flex items-center justify-center">{i + 1}</span>
                  <div>
                    <h3 className="font-semibold text-slate-900">{f.title}</h3>
                    <div className="flex flex-wrap gap-2 mt-1.5">
                      <span className={`text-xs px-2 py-0.5 rounded-full border ${CONFIDENCE_STYLES[f.confidence] || CONFIDENCE_STYLES.low}`}>
                        {f.confidence} confidence
                      </span>
                      <span className="text-xs px-2 py-0.5 rounded-full border border-slate-200 text-slate-600">{f.effort} effort</span>
                      {f.safe_fix && (
                        <span className="text-xs px-2 py-0.5 rounded-full border border-indigo-200 bg-indigo-50 text-indigo-700 inline-flex items-center gap-1">
                          <ShieldCheck className="w-3 h-3" /> Safe to automate
                        </span>
                      )}
                    </div>
                  </div>
                </div>
                <div className="text-right">
                  <p className="text-xl font-bold text-emerald-700">{money(f.monthly_savings)}/mo</p>
                  <p className="text-xs text-slate-500">{money(f.monthly_savings_low)} – {money(f.monthly_savings_high)}</p>
                </div>
              </div>
              <div className="grid md:grid-cols-2 gap-4 mt-4 text-sm">
                <div>
                  <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 mb-1.5">What we saw</p>
                  <ul className="space-y-1">
                    {f.evidence.map((e) => (
                      <li key={e} className="flex gap-2 text-slate-700"><TrendingUp className="w-4 h-4 shrink-0 text-slate-400 mt-0.5" />{e}</li>
                    ))}
                  </ul>
                </div>
                <div>
                  <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 mb-1.5">How to fix it</p>
                  <ul className="space-y-1">
                    {f.how_to.map((h) => (
                      <li key={h} className="flex gap-2 text-slate-700"><CheckCircle2 className="w-4 h-4 shrink-0 text-emerald-500 mt-0.5" />{h}</li>
                    ))}
                  </ul>
                </div>
              </div>
            </article>
          ))}
        </section>

        {r.one_time.spikes.length > 0 && (
          <section className="bg-white rounded-2xl border border-slate-200 p-8 print:border-0 print:p-0 break-inside-avoid">
            <h2 className="text-xl font-semibold">Spend spikes</h2>
            <p className="text-sm text-slate-600 mt-1">
              {money(r.one_time.avoidable_spend)} went on short-lived spikes above normal spend. Not counted in the savings above; budget
              alerts and anomaly detection catch these the same day.
            </p>
            <div className="mt-4 divide-y divide-slate-100">
              {r.one_time.spikes.map((s) => (
                <div key={`${s.service}-${s.start}`} className="flex flex-wrap justify-between gap-2 py-2 text-sm">
                  <span className="text-slate-800 font-medium">{s.service}</span>
                  <span className="text-slate-500">
                    {formatDate(s.start)}{s.days > 1 ? ` – ${formatDate(s.end)}` : ''} · normally {money(s.normal_daily_spend)}/day
                  </span>
                  <span className="text-amber-700 font-semibold">{money(s.avoidable_spend)} extra</span>
                </div>
              ))}
            </div>
          </section>
        )}

        {r.insights.length > 0 && (
          <section className="bg-white rounded-2xl border border-slate-200 p-8 print:border-0 print:p-0 space-y-3 break-inside-avoid">
            <h2 className="text-xl font-semibold">Also worth fixing</h2>
            {r.insights.map((ins) => (
              <div key={ins.id} className="flex gap-3">
                <Lightbulb className="w-5 h-5 shrink-0 text-amber-500 mt-0.5" />
                <div>
                  <p className="font-medium text-slate-900">{ins.title}</p>
                  <p className="text-sm text-slate-600">{ins.detail}</p>
                </div>
              </div>
            ))}
          </section>
        )}

        <section className="grid md:grid-cols-3 gap-4">
          <Breakdown title="Spend by category" items={r.spend.by_category} currency={cur} total={spend} />
          <Breakdown title="Spend by account" items={r.spend.by_account} currency={cur} total={spend} />
          <Breakdown title="Spend by cloud" items={r.spend.by_provider} currency={cur} total={spend} />
        </section>

        <section className="bg-white rounded-2xl border border-slate-200 p-6 print:border-0 print:p-0 text-xs text-slate-500 space-y-1">
          <p className="flex items-center gap-1.5 font-medium text-slate-600"><Info className="w-3.5 h-3.5" /> How these numbers were calculated</p>
          {r.data_notes.map((n) => <p key={n}>{n}</p>)}
        </section>

        <section className="rounded-2xl bg-gradient-to-r from-indigo-600 to-blue-600 text-white p-8 flex flex-col md:flex-row items-start md:items-center justify-between gap-4 print:hidden">
          <div>
            <h2 className="text-2xl font-semibold">Turn this report into savings</h2>
            <p className="text-indigo-100 mt-1">Track every fix, apply the safe ones with approval and rollback, and verify savings on your bill.</p>
          </div>
          <Link to="/signup" className="shrink-0 inline-flex items-center gap-2 px-6 py-3 rounded-xl bg-white text-indigo-700 font-semibold hover:bg-indigo-50">
            Start free <ArrowRight className="w-4 h-4" />
          </Link>
        </section>
      </div>
    </div>
  )
}
