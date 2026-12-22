import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Copy,
  FlaskConical,
  KeyRound,
  Loader2,
  RotateCcw,
  ShieldCheck,
  Wrench,
  XCircle,
} from 'lucide-react'
import { api } from '../api/client'
import { useAuth } from '../context/AuthContext'
import { formatApiError } from '../utils/apiError'
import { formatMoney } from '../utils/money'

const STATUS = {
  dry_run_failed: { label: 'Dry run failed', style: 'bg-red-500/15 text-red-300 border-red-500/30' },
  ready: { label: 'Awaiting approval', style: 'bg-amber-500/15 text-amber-300 border-amber-500/30' },
  approved: { label: 'Approved', style: 'bg-sky-500/15 text-sky-300 border-sky-500/30' },
  executing: { label: 'Applying…', style: 'bg-sky-500/15 text-sky-300 border-sky-500/30' },
  succeeded: { label: 'Applied', style: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30' },
  failed: { label: 'Failed', style: 'bg-red-500/15 text-red-300 border-red-500/30' },
  rolling_back: { label: 'Rolling back…', style: 'bg-sky-500/15 text-sky-300 border-sky-500/30' },
  rolled_back: { label: 'Rolled back', style: 'bg-slate-500/15 text-slate-300 border-slate-500/30' },
  rollback_failed: { label: 'Rollback failed', style: 'bg-red-500/15 text-red-300 border-red-500/30' },
  cancelled: { label: 'Cancelled', style: 'bg-slate-500/15 text-slate-400 border-slate-500/30' },
}
const IN_FLIGHT = ['executing', 'rolling_back']

const EVENT_LABELS = {
  requested: 'Fix requested',
  dry_run_requested: 'Dry run re-requested',
  dry_run_passed: 'Safety checks and dry run passed',
  dry_run_failed: 'Dry run failed',
  approved: 'Approved',
  executing: 'Applying change',
  succeeded: 'Change applied',
  failed: 'Change failed',
  rolling_back: 'Rollback started',
  rolled_back: 'Rolled back',
  rollback_failed: 'Rollback failed',
  cancelled: 'Cancelled',
}

const btn = 'inline-flex items-center gap-2 px-3 py-1.5 rounded-lg text-sm font-medium disabled:opacity-50'

function detailText(detail) {
  if (detail == null) return ''
  if (typeof detail === 'string') return detail
  return Object.entries(detail)
    .map(([k, v]) => `${k.replace(/_/g, ' ')}: ${typeof v === 'object' ? JSON.stringify(v) : v}`)
    .join(' · ')
}

function Section({ title, children }) {
  return (
    <div>
      <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 mb-1.5">{title}</p>
      {children}
    </div>
  )
}

function FixCard({ action, canApprove, open, onToggle, onRun, busy }) {
  const status = STATUS[action.status] || { label: action.status, style: '' }
  const plan = action.plan || {}
  const checks = action.dry_run?.checks || []
  const inFlight = IN_FLIGHT.includes(action.status)
  const ref = useRef(null)

  useEffect(() => {
    if (open) ref.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  }, [open])

  const confirmRun = (op, message) => {
    if (window.confirm(message)) onRun(action, op)
  }

  return (
    <article ref={ref} className={`rounded-xl border bg-slate-900/50 ${open ? 'border-primary-500/40' : 'border-slate-800'}`}>
      <button type="button" onClick={onToggle} className="w-full flex flex-wrap items-center gap-3 p-4 text-left">
        <Wrench className="w-5 h-5 text-primary-400 shrink-0" />
        <div className="flex-1 min-w-[12rem]">
          <p className="text-white font-medium">{action.title}</p>
          <p className="text-xs text-slate-400">
            {action.resource_name && action.resource_name !== action.resource_id ? `${action.resource_name} · ` : ''}
            <span className="font-mono">{action.resource_id}</span> · {action.region}
            {action.mode === 'simulated' && <span className="ml-2 text-amber-300">simulated</span>}
          </p>
        </div>
        <div className="text-right">
          <p className="text-emerald-300 font-semibold">{formatMoney(action.estimated_monthly_savings_inr, 'INR')}/mo</p>
          <p className="text-xs text-slate-500">{formatMoney(action.estimated_monthly_savings_usd, 'USD')}/mo</p>
        </div>
        <span className={`text-xs px-2 py-1 rounded-full border inline-flex items-center gap-1 ${status.style}`}>
          {inFlight && <Loader2 className="w-3 h-3 animate-spin" />}
          {status.label}
        </span>
        {open ? <ChevronUp className="w-4 h-4 text-slate-500" /> : <ChevronDown className="w-4 h-4 text-slate-500" />}
      </button>

      {open && (
        <div className="px-4 pb-4 space-y-4 text-sm">
          {action.error_message && (
            <p role="alert" className="rounded-lg border border-red-500/40 bg-red-500/10 text-red-200 px-3 py-2">{action.error_message}</p>
          )}

          <div className="grid md:grid-cols-2 gap-4">
            {plan.changes && (
              <Section title={['succeeded', 'rolling_back', 'rolled_back', 'rollback_failed'].includes(action.status) ? 'What was changed' : 'What will change'}>
                <ul className="space-y-1 text-slate-200">
                  {plan.changes.map((c) => <li key={c}>• {c}</li>)}
                </ul>
              </Section>
            )}
            {plan.impact && (
              <Section title="Impact">
                <ul className="space-y-1 text-slate-300">
                  {plan.impact.map((c) => <li key={c}>• {c}</li>)}
                </ul>
              </Section>
            )}
            {checks.length > 0 && (
              <Section title="Safety checks">
                <ul className="space-y-1">
                  {checks.map((c) => (
                    <li key={c.name} className="flex gap-2">
                      {c.passed ? <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" /> : <XCircle className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />}
                      <span className={c.passed ? 'text-slate-300' : 'text-red-200'}>
                        {c.name}
                        <span className="text-slate-500"> — {c.detail}</span>
                      </span>
                    </li>
                  ))}
                </ul>
              </Section>
            )}
            {action.dry_run && (
              <Section title="Dry run">
                <p className={action.dry_run.passed ? 'text-emerald-300' : 'text-red-300'}>{action.dry_run.message}</p>
                {(action.dry_run.calls || []).map((c) => (
                  <p key={c} className="font-mono text-xs text-slate-400 mt-1">{c}</p>
                ))}
              </Section>
            )}
            {plan.rollback && (
              <Section title="Rollback">
                <p className="text-slate-300 flex gap-2"><RotateCcw className="w-4 h-4 shrink-0 mt-0.5 text-slate-500" />{plan.rollback}</p>
              </Section>
            )}
            {(action.result || action.rollback_result) && (
              <Section title="Result">
                {action.result && <p className="text-slate-300">{detailText(action.result)}</p>}
                {action.rollback_result && <p className="text-slate-400 mt-1">Rollback: {detailText(action.rollback_result)}</p>}
              </Section>
            )}
          </div>

          <Section title="Audit trail">
            <ol className="border-l border-slate-700 pl-4 space-y-2">
              {action.events.map((e, i) => (
                <li key={`${e.at}-${i}`} className="relative">
                  <span className="absolute -left-[21px] top-1.5 w-2.5 h-2.5 rounded-full bg-slate-600" />
                  <p className="text-slate-200">
                    {EVENT_LABELS[e.event] || e.event}
                    {e.actor_name && <span className="text-slate-500"> by {e.actor_name}</span>}
                  </p>
                  <p className="text-xs text-slate-500">
                    {new Date(e.at).toLocaleString('en-IN')}
                    {e.detail && e.event !== 'requested' ? ` · ${detailText(e.detail)}` : ''}
                  </p>
                </li>
              ))}
            </ol>
          </Section>

          <div className="flex flex-wrap gap-2 pt-2 border-t border-slate-800">
            {action.status === 'ready' && canApprove && (
              <button type="button" disabled={busy} onClick={() => onRun(action, 'approve')} className={`${btn} bg-sky-600 hover:bg-sky-500 text-white`}>
                <ShieldCheck className="w-4 h-4" /> Approve
              </button>
            )}
            {action.status === 'approved' && canApprove && (
              <button
                type="button"
                disabled={busy}
                onClick={() => confirmRun('execute', `Apply this change to ${action.resource_id}${action.mode === 'simulated' ? ' (simulated)' : ' in your AWS account'}?`)}
                className={`${btn} bg-emerald-600 hover:bg-emerald-500 text-white`}
              >
                <Wrench className="w-4 h-4" /> Apply now
              </button>
            )}
            {['ready', 'approved', 'dry_run_failed'].includes(action.status) && (
              <button type="button" disabled={busy} onClick={() => onRun(action, 'dryRun')} className={`${btn} bg-slate-800 hover:bg-slate-700 text-slate-200`}>
                <FlaskConical className="w-4 h-4" /> Re-run dry run
              </button>
            )}
            {['succeeded', 'rollback_failed'].includes(action.status) && canApprove && (
              <button
                type="button"
                disabled={busy}
                onClick={() => confirmRun('rollback', `Roll back this change on ${action.resource_id}?`)}
                className={`${btn} bg-amber-600 hover:bg-amber-500 text-white`}
              >
                <RotateCcw className="w-4 h-4" /> {action.status === 'rollback_failed' ? 'Retry rollback' : 'Roll back'}
              </button>
            )}
            {['ready', 'approved', 'dry_run_failed', 'failed'].includes(action.status) && (
              <button type="button" disabled={busy} onClick={() => onRun(action, 'cancel')} className={`${btn} text-slate-400 hover:text-white`}>
                Cancel fix
              </button>
            )}
            {!canApprove && ['ready', 'approved', 'succeeded'].includes(action.status) && (
              <p className="text-xs text-slate-500 self-center">An organization owner or admin must approve and apply this fix.</p>
            )}
            {busy && <Loader2 className="w-4 h-4 animate-spin text-slate-400 self-center" />}
          </div>
        </div>
      )}
    </article>
  )
}

export default function SafeFixes() {
  const { currentOrg } = useAuth()
  const orgId = currentOrg?.id || ''
  const [params, setParams] = useSearchParams()
  const [data, setData] = useState(null)
  const [catalog, setCatalog] = useState(null)
  const [error, setError] = useState('')
  const [busyId, setBusyId] = useState('')
  const [showPolicy, setShowPolicy] = useState(false)
  const [copied, setCopied] = useState('')
  const openId = params.get('action') || ''

  const load = useCallback(async () => {
    if (!orgId) return
    const { data: res } = await api.fixes.list(orgId)
    setData(res)
  }, [orgId])

  useEffect(() => {
    load().catch((e) => setError(formatApiError(e)))
    api.fixes.catalog().then(({ data: res }) => setCatalog(res)).catch(() => {})
  }, [load])

  const inFlight = useMemo(() => (data?.actions || []).some((a) => IN_FLIGHT.includes(a.status)), [data])
  useEffect(() => {
    if (!inFlight) return undefined
    const t = setInterval(() => load().catch(() => {}), 3000)
    return () => clearInterval(t)
  }, [inFlight, load])

  const toggle = (id) => setParams(openId === id ? {} : { action: id }, { replace: true })

  const run = async (action, op) => {
    setBusyId(action.id)
    setError('')
    try {
      await api.fixes[op](orgId, action.id)
      await load()
    } catch (e) {
      setError(formatApiError(e))
      await load().catch(() => {})
    } finally {
      setBusyId('')
    }
  }

  const copyPolicy = async () => {
    try {
      await navigator.clipboard.writeText(JSON.stringify(catalog.iam_policy, null, 2))
      setCopied('Copied')
    } catch {
      setCopied('Copy failed; select the text instead')
    }
    setTimeout(() => setCopied(''), 2500)
  }

  const actions = data?.actions || []
  const summary = data?.summary
  const simulated = actions.some((a) => a.mode === 'simulated')

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-white flex items-center gap-2">
          <ShieldCheck className="w-6 h-6 text-emerald-400" /> Safe fixes
        </h1>
        <p className="text-slate-400 text-sm max-w-3xl">
          Every fix runs safety checks and an AWS dry run first, needs an owner or admin to approve it, and can be rolled
          back in one click. Each step is recorded in the audit trail.
        </p>
      </div>

      {summary && (
        <div className="grid sm:grid-cols-3 gap-4">
          <div className="glass-card p-4">
            <p className="text-xs text-slate-400">Savings applied</p>
            <p className="text-2xl font-bold text-emerald-300">{formatMoney(summary.applied_monthly_savings_inr, 'INR')}<span className="text-sm text-slate-400">/mo</span></p>
            <p className="text-xs text-slate-500">{formatMoney(summary.applied_monthly_savings_usd, 'USD')}/mo · {summary.applied_count} {summary.applied_count === 1 ? 'fix' : 'fixes'}</p>
          </div>
          <div className="glass-card p-4">
            <p className="text-xs text-slate-400">Awaiting approval</p>
            <p className="text-2xl font-bold text-amber-300">{summary.awaiting_approval}</p>
            <p className="text-xs text-slate-500">{data.can_approve ? 'You can approve these' : 'An owner or admin approves fixes'}</p>
          </div>
          <div className="glass-card p-4">
            <p className="text-xs text-slate-400">All fixes</p>
            <p className="text-2xl font-bold text-white">{actions.length}</p>
            <Link to="/infra-intelligence" className="text-xs text-primary-300 hover:underline">Find more in Infrastructure Intelligence</Link>
          </div>
        </div>
      )}

      {simulated && (
        <p className="flex gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-200">
          <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
          Fixes marked simulated come from a demo connector without AWS keys. They show the full flow but make no changes in any cloud account.
        </p>
      )}

      {error && <p role="alert" className="rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-sm text-red-200">{error}</p>}

      {catalog && (
        <section className="rounded-xl border border-slate-800 bg-slate-900/40">
          <button type="button" onClick={() => setShowPolicy((v) => !v)} className="w-full flex items-center justify-between px-4 py-3 text-left">
            <span className="flex items-center gap-2 text-white font-medium">
              <KeyRound className="w-4 h-4 text-sky-400" /> Allow CloudCost to apply fixes in AWS
            </span>
            {showPolicy ? <ChevronUp className="w-4 h-4 text-slate-500" /> : <ChevronDown className="w-4 h-4 text-slate-500" />}
          </button>
          {showPolicy && (
            <div className="px-4 pb-4 space-y-3 text-sm text-slate-300">
              <p>
                Scans only need read access. To apply fixes, attach this policy to the connector&apos;s IAM role. Tag any
                resource with <code className="text-amber-300">{catalog.protect_tag}=true</code> to keep it out of
                automated fixes; the policy also denies changes to those resources.
              </p>
              <div className="relative">
                <pre className="text-xs font-mono bg-slate-950 rounded-lg p-3 overflow-x-auto text-slate-400 max-h-72">
                  {JSON.stringify(catalog.iam_policy, null, 2)}
                </pre>
                <button type="button" onClick={copyPolicy} className="absolute top-2 right-2 inline-flex items-center gap-1 px-2 py-1 rounded bg-slate-800 text-xs text-slate-300 hover:text-white">
                  <Copy className="w-3.5 h-3.5" /> {copied || 'Copy'}
                </button>
              </div>
            </div>
          )}
        </section>
      )}

      {data === null && !error ? (
        <Loader2 className="w-6 h-6 text-primary-400 animate-spin" aria-label="Loading fixes" />
      ) : actions.length === 0 ? (
        <div className="glass-card p-8 text-center space-y-2">
          <Clock className="w-8 h-8 text-slate-500 mx-auto" />
          <p className="text-white font-medium">No fixes yet</p>
          <p className="text-sm text-slate-400">
            Run a scan in <Link to="/infra-intelligence" className="text-primary-300 hover:underline">Infrastructure Intelligence</Link> and
            click <span className="text-white">Fix safely</span> on an idle instance, unattached volume or gp2 volume.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {actions.map((a) => (
            <FixCard
              key={a.id}
              action={a}
              canApprove={data.can_approve}
              open={openId === a.id}
              onToggle={() => toggle(a.id)}
              onRun={run}
              busy={busyId === a.id}
            />
          ))}
        </div>
      )}
    </div>
  )
}
