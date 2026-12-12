import { useEffect, useState } from 'react'
import { Loader2, RotateCcw } from 'lucide-react'
import api from '../api/client.js'

function progress(p) {
  const done = []
  if (p.match) done.push(`match ${p.match.match_score}`)
  if (p.skill_gap) done.push(`${p.skill_gap.missing_skills.length} gaps`)
  if (p.roadmap) done.push('roadmap')
  if (p.interview_questions?.length) done.push(`${p.interview_questions.length} questions`)
  return done.join(' · ')
}

// Treat timestamps without an offset as UTC for older saved entries.
function parseTimestamp(value) {
  const hasZone = /(Z|[+-]\d{2}:?\d{2})$/i.test(value)
  return new Date(hasZone ? value : `${value}Z`)
}

export default function HistoryPanel({ onRestore, onRestoreWorkflow = undefined }) {
  const [runs, setRuns] = useState(null)
  const [workflows, setWorkflows] = useState([])
  const [workflowError, setWorkflowError] = useState('')

  useEffect(() => {
    api
      .history()
      .then((res) => setRuns(res.data))
      .catch(() => setRuns([]))
  }, [])

  useEffect(() => {
    api
      .analysisRuns()
      .then((res) => setWorkflows(res.data))
      .catch(() => {
        setWorkflowError('Could not load saved preparation plans. Reopen History to retry.')
      })
  }, [])

  if (runs === null) return <Loader2 className="animate-spin text-muted" size={20} />

  return (
    <div className="space-y-6">
      <div>
        <h2 className="font-display text-xl font-semibold">History</h2>
        <p className="text-sm text-muted mt-1">
          Your recent job analyses. Restore one to pick up where you left off.
        </p>
      </div>
      {workflowError && (
        <p role="alert" className="text-sm text-signal-red">
          {workflowError}
        </p>
      )}
      {workflows.map((run) => (
        <div key={run.id} className="panel p-5 flex flex-wrap items-center justify-between gap-4">
          <div>
            <p className="text-sm font-medium">
              {run.job.title} · {run.job.company}
            </p>
            <p className="text-xs text-muted mt-1">
              {run.completed_steps.length} of 4 stages saved · {run.status}
            </p>
            <p className="text-xs text-muted mt-1">
              {parseTimestamp(run.updated_at).toLocaleString()}
            </p>
          </div>
          <button className="btn-secondary" onClick={() => onRestoreWorkflow(run)}>
            {run.status === 'completed' ? 'View preparation plan' : 'Open saved plan'}
          </button>
        </div>
      ))}
      {runs.length === 0 && workflows.length === 0 && (
        <p className="text-sm text-muted">Nothing yet. Analyze a job and it will show up here.</p>
      )}
      <div className="space-y-3">
        {runs.map((r) => (
          <div key={r.id} className="panel p-5 flex items-center justify-between gap-4">
            <div className="min-w-0">
              <p className="text-sm font-medium truncate">
                {r.payload.job?.title || 'Analysis'}
                {r.payload.job?.company ? ` · ${r.payload.job.company}` : ''}
              </p>
              <p className="text-xs text-muted mt-0.5">
                {parseTimestamp(r.created_at).toLocaleString()}
                {progress(r.payload) ? ` · ${progress(r.payload)}` : ''}
              </p>
            </div>
            <button
              onClick={() => onRestore(r.payload)}
              className="btn-secondary !px-3 !py-1.5 text-xs shrink-0"
            >
              <RotateCcw size={13} /> Restore
            </button>
          </div>
        ))}
      </div>
    </div>
  )
}
