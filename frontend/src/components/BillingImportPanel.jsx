import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ChevronDown, ChevronUp, DownloadCloud, Database, FileText, FileUp, Loader2, Sparkles, Trash2 } from 'lucide-react'
import { api } from '../api/client'
import { formatApiError } from '../utils/apiError'
import { formatMoney } from '../utils/money'

const SAMPLE_URL = `${import.meta.env.BASE_URL}samples/focus-sample.csv`

const STATUS_STYLES = {
  completed: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  replaced: 'bg-slate-500/15 text-slate-400 border-slate-500/30',
  failed: 'bg-red-500/15 text-red-300 border-red-500/30',
}

const inputClass = 'w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white placeholder-slate-600'

export default function BillingImportPanel({ orgSlug, orgId, onImported }) {
  const [state, setState] = useState(null)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState('')
  const [message, setMessage] = useState(null)
  const [connectors, setConnectors] = useState([])
  const [s3, setS3] = useState({ connector_id: '', bucket: '', prefix: '', billing_period: '' })
  const fileInput = useRef(null)

  const load = useCallback(async () => {
    if (!orgSlug) return
    const { data } = await api.billing.listImports(orgSlug)
    setState(data)
    setOpen((wasOpen) => wasOpen || !data.has_data)
  }, [orgSlug])

  useEffect(() => {
    load().catch((e) => setMessage({ kind: 'error', text: formatApiError(e) }))
  }, [load])

  useEffect(() => {
    if (!orgId) return
    api.intelligence
      .listConnectors(orgId)
      .then(({ data }) => {
        const aws = (data || []).filter((c) => c.provider === 'aws')
        setConnectors(aws)
        setS3((prev) => ({ ...prev, connector_id: prev.connector_id || aws[0]?.id || '' }))
      })
      .catch(() => setConnectors([]))
  }, [orgId])

  const finish = async (label, imp) => {
    setMessage({
      kind: 'success',
      text: `${label}: ${imp.rows_read.toLocaleString('en-IN')} rows, ${imp.period_start} to ${imp.period_end}, ${formatMoney(imp.total_billed_cost, imp.currency)} billed.`,
    })
    await load()
    onImported?.()
  }

  const run = async (kind, fn) => {
    setBusy(kind)
    setMessage(null)
    try {
      await fn()
    } catch (e) {
      setMessage({ kind: 'error', text: formatApiError(e) })
      await load().catch(() => {})
    } finally {
      setBusy('')
    }
  }

  const uploadFile = (file) =>
    run('upload', async () => {
      const { data } = await api.billing.upload(orgSlug, file)
      await finish(`Imported ${file.name}`, data)
    })

  const uploadSample = () =>
    run('sample', async () => {
      const res = await fetch(SAMPLE_URL)
      if (!res.ok) throw new Error('Sample file could not be downloaded.')
      const file = new File([await res.blob()], 'focus-sample.csv', { type: 'text/csv' })
      const { data } = await api.billing.upload(orgSlug, file)
      await finish('Imported sample data', data)
    })

  const importS3 = (e) => {
    e.preventDefault()
    run('s3', async () => {
      const { data } = await api.billing.importFromS3(orgSlug, {
        connector_id: s3.connector_id,
        bucket: s3.bucket.trim(),
        prefix: s3.prefix.trim(),
        billing_period: s3.billing_period || null,
      })
      await finish(`Imported CUR from ${data.source_name}`, data)
    })
  }

  const removeImport = (imp) => {
    if (!window.confirm(`Delete "${imp.source_name}" and its billing data?`)) return
    run(`delete-${imp.id}`, async () => {
      await api.billing.deleteImport(orgSlug, imp.id)
      setMessage({ kind: 'success', text: 'Import deleted.' })
      await load()
      onImported?.()
    })
  }

  const createReport = () =>
    run('report', async () => {
      const { data } = await api.savings.createOrgReport(orgSlug)
      setMessage({
        kind: 'success',
        text: `Savings report ready: ${formatMoney(data.monthly_savings, data.currency)}/month identified.`,
        href: `/report/${data.token}`,
      })
      setOpen(true)
    })

  const imports = state?.imports || []

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/40">
      <div className="flex items-center gap-2 pr-3">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex-1 flex items-center justify-between gap-3 px-4 py-3 text-left"
      >
        <span className="flex items-center gap-2 text-white font-medium">
          <Database className="w-5 h-5 text-cyan-400" />
          Billing data
          {state?.has_data ? (
            <span className="text-xs font-normal text-emerald-300">
              Live · {state.data_start} to {state.data_end}
            </span>
          ) : (
            <span className="text-xs font-normal text-amber-300">No billing data imported yet</span>
          )}
        </span>
        {open ? <ChevronUp className="w-4 h-4 text-slate-400" /> : <ChevronDown className="w-4 h-4 text-slate-400" />}
      </button>
      {state?.has_data && (
        <button
          type="button"
          onClick={createReport}
          disabled={busy === 'report'}
          className="shrink-0 inline-flex items-center gap-2 px-3 py-1.5 rounded-lg bg-emerald-600/90 hover:bg-emerald-500 disabled:opacity-60 text-white text-sm font-medium"
        >
          {busy === 'report' ? <Loader2 className="w-4 h-4 animate-spin" /> : <FileText className="w-4 h-4" />}
          Savings report
        </button>
      )}
      </div>

      {open && (
        <div className="px-4 pb-4 space-y-4">
          {message && (
            <div
              role={message.kind === 'error' ? 'alert' : 'status'}
              className={`rounded-lg px-3 py-2 text-sm border ${
                message.kind === 'error'
                  ? 'border-red-500/40 bg-red-500/10 text-red-200'
                  : 'border-emerald-500/30 bg-emerald-500/10 text-emerald-200'
              }`}
            >
              {message.text}
              {message.href && (
                <Link to={message.href} target="_blank" rel="noopener" className="ml-2 underline font-medium">
                  Open report
                </Link>
              )}
            </div>
          )}

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="rounded-lg border border-slate-800 bg-slate-950/50 p-4 space-y-3">
              <h3 className="text-sm font-medium text-white flex items-center gap-2">
                <FileUp className="w-4 h-4 text-violet-300" /> Upload a billing export
              </h3>
              <p className="text-xs text-slate-400">
                FOCUS 1.x CSV from AWS, Azure, GCP or OCI, or an AWS Cost and Usage Report CSV.
                Accepts .csv, .csv.gz or .zip up to 200 MB. Re-uploading a period replaces it.
              </p>
              <input
                ref={fileInput}
                type="file"
                accept=".csv,.gz,.zip"
                className="hidden"
                onChange={(e) => {
                  const file = e.target.files?.[0]
                  e.target.value = ''
                  if (file) uploadFile(file)
                }}
              />
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  disabled={!!busy}
                  onClick={() => fileInput.current?.click()}
                  className="btn-primary inline-flex items-center gap-2 text-sm disabled:opacity-50"
                >
                  {busy === 'upload' ? <Loader2 className="w-4 h-4 animate-spin" /> : <FileUp className="w-4 h-4" />}
                  Choose file
                </button>
                <button
                  type="button"
                  disabled={!!busy}
                  onClick={uploadSample}
                  className="inline-flex items-center gap-2 rounded-lg px-3 py-2 text-sm border border-slate-600 text-slate-200 hover:bg-slate-800 disabled:opacity-50"
                >
                  {busy === 'sample' ? <Loader2 className="w-4 h-4 animate-spin" /> : <Sparkles className="w-4 h-4" />}
                  Try with sample data
                </button>
              </div>
              <a href={SAMPLE_URL} download className="text-xs text-cyan-300 hover:text-cyan-200">
                Download the sample FOCUS file (AWS India, INR, Sep–Nov 2026)
              </a>
            </div>

            <form onSubmit={importS3} className="rounded-lg border border-slate-800 bg-slate-950/50 p-4 space-y-3">
              <h3 className="text-sm font-medium text-white flex items-center gap-2">
                <DownloadCloud className="w-4 h-4 text-amber-300" /> AWS Cost and Usage Report from S3
              </h3>
              {connectors.length === 0 ? (
                <p className="text-xs text-slate-400">
                  Add an AWS connector on{' '}
                  <Link to="/infra-intelligence" className="text-cyan-300 hover:text-cyan-200">Infrastructure Intelligence</Link>{' '}
                  first. Its role or keys need <code className="text-slate-300">s3:ListBucket</code> and{' '}
                  <code className="text-slate-300">s3:GetObject</code> on the CUR bucket.
                </p>
              ) : (
                <>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    <select
                      value={s3.connector_id}
                      onChange={(e) => setS3({ ...s3, connector_id: e.target.value })}
                      className={inputClass}
                      aria-label="AWS connector"
                    >
                      {connectors.map((c) => <option key={c.id} value={c.id}>{c.display_name}</option>)}
                    </select>
                    <input
                      value={s3.bucket}
                      onChange={(e) => setS3({ ...s3, bucket: e.target.value })}
                      placeholder="cur-bucket-name"
                      className={inputClass}
                      aria-label="S3 bucket"
                      required
                    />
                    <input
                      value={s3.prefix}
                      onChange={(e) => setS3({ ...s3, prefix: e.target.value })}
                      placeholder="prefix/report-name (optional)"
                      className={inputClass}
                      aria-label="S3 prefix"
                    />
                    <input
                      type="month"
                      value={s3.billing_period}
                      onChange={(e) => setS3({ ...s3, billing_period: e.target.value })}
                      className={inputClass}
                      aria-label="Billing period (optional)"
                      title="Leave empty to import the latest 6 months"
                    />
                  </div>
                  <p className="text-xs text-slate-500">
                    CSV (gzip) CUR or CUR 2.0 exports. Leave the month empty to import the latest six billing periods.
                  </p>
                  <button
                    type="submit"
                    disabled={!!busy || !s3.bucket.trim()}
                    className="inline-flex items-center gap-2 rounded-lg px-3 py-2 text-sm border border-amber-500/40 bg-amber-500/10 text-amber-100 hover:bg-amber-500/20 disabled:opacity-50"
                  >
                    {busy === 's3' ? <Loader2 className="w-4 h-4 animate-spin" /> : <DownloadCloud className="w-4 h-4" />}
                    Import from S3
                  </button>
                </>
              )}
            </form>
          </div>

          {imports.length > 0 && (
            <div className="overflow-x-auto">
              <table className="min-w-full text-sm">
                <thead>
                  <tr className="text-slate-500 border-b border-slate-800 text-left">
                    <th className="py-2 pr-3">Source</th>
                    <th className="py-2 pr-3">Format</th>
                    <th className="py-2 pr-3">Period</th>
                    <th className="py-2 pr-3 text-right">Rows</th>
                    <th className="py-2 pr-3 text-right">Billed</th>
                    <th className="py-2 pr-3">Status</th>
                    <th className="py-2" />
                  </tr>
                </thead>
                <tbody>
                  {imports.map((imp) => (
                    <tr key={imp.id} className="border-b border-slate-800/70 text-slate-200 align-top">
                      <td className="py-2 pr-3 max-w-[260px] truncate" title={imp.source_name}>{imp.source_name}</td>
                      <td className="py-2 pr-3 text-slate-400">{imp.detected_format === 'aws_cur' ? 'AWS CUR' : imp.detected_format.toUpperCase()}</td>
                      <td className="py-2 pr-3 text-slate-400">{imp.period_start ? `${imp.period_start} → ${imp.period_end}` : '—'}</td>
                      <td className="py-2 pr-3 text-right">{imp.rows_read.toLocaleString('en-IN')}</td>
                      <td className="py-2 pr-3 text-right">{imp.status === 'failed' ? '—' : formatMoney(imp.total_billed_cost, imp.currency)}</td>
                      <td className="py-2 pr-3">
                        <span className={`text-xs px-2 py-0.5 rounded-full border ${STATUS_STYLES[imp.status] || STATUS_STYLES.replaced}`}>{imp.status}</span>
                        {imp.error_message && <p className="text-xs text-red-300 mt-1 max-w-[320px]">{imp.error_message}</p>}
                      </td>
                      <td className="py-2 text-right">
                        <button
                          type="button"
                          onClick={() => removeImport(imp)}
                          disabled={!!busy}
                          className="p-1.5 rounded-md text-slate-500 hover:text-red-300 hover:bg-red-500/10 disabled:opacity-40"
                          aria-label={`Delete ${imp.source_name}`}
                        >
                          {busy === `delete-${imp.id}` ? <Loader2 className="w-4 h-4 animate-spin" /> : <Trash2 className="w-4 h-4" />}
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
