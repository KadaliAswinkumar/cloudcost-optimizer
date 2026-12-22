import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ExternalLink, FileUp, Inbox, Loader2, RefreshCw } from 'lucide-react'
import { api } from '../api/client'
import { useAuth } from '../context/AuthContext'
import { formatApiError } from '../utils/apiError'
import { formatMoney } from '../utils/money'
import { spendBandLabel } from '../utils/savings'

const STATUS_STYLES = {
  new: 'text-sky-300',
  report_ready: 'text-emerald-300',
  contacted: 'text-amber-300',
  qualified: 'text-purple-300',
  won: 'text-emerald-400',
  lost: 'text-slate-500',
}

function LeadRow({ lead, statuses, onChange, onError }) {
  const [notes, setNotes] = useState(lead.notes || '')
  const [busy, setBusy] = useState('')
  const [saved, setSaved] = useState(false)
  const fileInput = useRef(null)
  const notesDirty = notes !== (lead.notes || '')

  const save = async (body, kind) => {
    setBusy(kind)
    try {
      const { data } = await api.savings.updateLead(lead.id, body)
      onChange({ ...lead, ...data, report: lead.report })
      if (kind === 'notes') setSaved(true)
    } catch (e) {
      onError(formatApiError(e))
    } finally {
      setBusy('')
    }
  }

  const attach = async (file) => {
    setBusy('report')
    try {
      const { data } = await api.savings.attachLeadReport(lead.id, file)
      onChange(data)
    } catch (e) {
      onError(formatApiError(e))
    } finally {
      setBusy('')
    }
  }

  return (
    <tr className="border-t border-slate-800 align-top">
      <td className="py-3 pr-4">
        <p className="text-white font-medium">{lead.company}</p>
        <p className="text-slate-400">{lead.name}</p>
        <a href={`mailto:${lead.email}`} className="text-primary-300 hover:underline">{lead.email}</a>
        {lead.phone && <p className="text-slate-500">{lead.phone}</p>}
        {lead.message && <p className="text-slate-500 mt-1 max-w-xs whitespace-pre-wrap">“{lead.message}”</p>}
      </td>
      <td className="py-3 pr-4 text-slate-300">
        <p>{spendBandLabel(lead.monthly_spend_band)}</p>
        <p className="text-slate-500 uppercase text-xs mt-1">{lead.clouds.join(', ') || '—'}</p>
        <p className="text-slate-500 text-xs mt-1">{new Date(lead.created_at).toLocaleString('en-IN')}</p>
      </td>
      <td className="py-3 pr-4">
        {lead.report ? (
          <Link to={`/report/${lead.report.token}`} target="_blank" rel="noopener" className="inline-flex items-center gap-1 text-emerald-300 hover:underline">
            {formatMoney(lead.report.monthly_savings, lead.report.currency)}/mo <ExternalLink className="w-3.5 h-3.5" />
          </Link>
        ) : (
          <span className="text-slate-500">No report yet</span>
        )}
        <button
          type="button"
          onClick={() => fileInput.current?.click()}
          disabled={busy === 'report'}
          className="mt-2 flex items-center gap-1.5 text-xs text-slate-400 hover:text-white"
        >
          {busy === 'report' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <FileUp className="w-3.5 h-3.5" />}
          {lead.report ? 'Replace from bill' : 'Build from bill'}
        </button>
        <input
          ref={fileInput}
          type="file"
          accept=".csv,.gz,.zip"
          className="hidden"
          aria-label={`Billing file for ${lead.company}`}
          onChange={(e) => {
            const file = e.target.files?.[0]
            e.target.value = ''
            if (file) attach(file)
          }}
        />
      </td>
      <td className="py-3 pr-4">
        <select
          value={lead.status}
          onChange={(e) => save({ status: e.target.value }, 'status')}
          disabled={busy === 'status'}
          aria-label={`Status for ${lead.company}`}
          className={`bg-slate-950 border border-slate-700 rounded-lg px-2 py-1.5 text-sm ${STATUS_STYLES[lead.status] || 'text-white'}`}
        >
          {statuses.map((s) => (
            <option key={s} value={s}>{s.replace('_', ' ')}</option>
          ))}
        </select>
      </td>
      <td className="py-3">
        <textarea
          rows={2}
          value={notes}
          onChange={(e) => {
            setNotes(e.target.value)
            setSaved(false)
          }}
          onBlur={() => notesDirty && save({ notes }, 'notes')}
          placeholder="Notes"
          aria-label={`Notes for ${lead.company}`}
          className="w-full min-w-[12rem] bg-slate-950 border border-slate-700 rounded-lg px-2 py-1.5 text-sm text-white placeholder-slate-600"
        />
        <div className="h-5 text-xs">
          {busy === 'notes' ? (
            <span className="text-slate-400">Saving…</span>
          ) : notesDirty ? (
            <button type="button" onClick={() => save({ notes }, 'notes')} className="text-primary-300 hover:underline">
              Save note
            </button>
          ) : (
            saved && <span className="text-emerald-400">Saved</span>
          )}
        </div>
      </td>
    </tr>
  )
}

export default function Leads() {
  const { user } = useAuth()
  const [leads, setLeads] = useState(null)
  const [statuses, setStatuses] = useState([])
  const [filter, setFilter] = useState('')
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    setError('')
    try {
      const { data } = await api.savings.listLeads(filter)
      setLeads(data.leads)
      setStatuses(data.statuses)
    } catch (e) {
      setError(formatApiError(e))
      setLeads([])
    }
  }, [filter])

  useEffect(() => {
    if (user?.is_admin) load()
  }, [load, user])

  if (!user?.is_admin) {
    return <p className="text-slate-400">This page is only available to CloudCost admins.</p>
  }

  const updateLead = (updated) => setLeads((list) => list.map((l) => (l.id === updated.id ? updated : l)))

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-white flex items-center gap-2"><Inbox className="w-6 h-6 text-primary-400" /> Savings scan leads</h1>
          <p className="text-slate-400 text-sm">Requests from the free savings scan on the home page. Reply within 24 hours.</p>
        </div>
        <div className="flex items-center gap-2">
          <select
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            aria-label="Filter by status"
            className="bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white"
          >
            <option value="">All statuses</option>
            {statuses.map((s) => <option key={s} value={s}>{s.replace('_', ' ')}</option>)}
          </select>
          <button onClick={load} className="p-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300" aria-label="Refresh">
            <RefreshCw className="w-4 h-4" />
          </button>
        </div>
      </div>

      {error && <p role="alert" className="text-sm text-red-300 border border-red-500/40 bg-red-500/10 rounded-lg px-3 py-2">{error}</p>}

      {leads === null ? (
        <Loader2 className="w-6 h-6 text-primary-400 animate-spin" aria-label="Loading leads" />
      ) : leads.length === 0 ? (
        <p className="text-slate-400">No leads yet.</p>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/40 px-4">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs uppercase tracking-wide text-slate-500">
                <th className="py-3 pr-4 font-medium">Lead</th>
                <th className="py-3 pr-4 font-medium">Spend</th>
                <th className="py-3 pr-4 font-medium">Report</th>
                <th className="py-3 pr-4 font-medium">Status</th>
                <th className="py-3 font-medium">Notes</th>
              </tr>
            </thead>
            <tbody>
              {leads.map((lead) => (
                <LeadRow key={lead.id} lead={lead} statuses={statuses} onChange={updateLead} onError={setError} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
