/** Continue saved stages with bounded waiting; cancellation never sends another request. */
export async function continuePreparation(api, initial, options) {
  const {
    onUpdate,
    isCurrent = () => true,
    sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
    now = () => Date.now(),
    maxDurationMs = 180000,
    restartDeadline = false,
  } = options
  let saved = initial
  let first = true
  const fallbackDeadline = now() + maxDurationMs
  for (let poll = 0; poll < 64 && isCurrent(); poll += 1) {
    if (saved.status === 'completed') return saved
    const serverDeadline = Date.parse(saved.deadline_at || '')
    const deadline =
      Number.isFinite(serverDeadline) && !(first && restartDeadline)
        ? Math.min(serverDeadline, fallbackDeadline)
        : fallbackDeadline
    if (now() >= deadline) {
      throw new Error('Your progress is saved. Resume again when the service is available.')
    }
    if (saved.status === 'failed' && !first) return saved
    if (saved.status === 'waiting' || saved.status === 'running') {
      const delay = Math.max(1000, Number(saved.retry_after_seconds || 2) * 1000)
      const until = Math.min(now() + delay, deadline)
      while (isCurrent() && now() < until) await sleep(Math.min(1000, until - now()))
      if (!isCurrent()) return null
      if (now() >= deadline) {
        throw new Error('Your progress is saved. Resume again when the service is available.')
      }
    }
    const response =
      saved.status === 'running'
        ? await api.getAnalysisRun(saved.id)
        : await api.resumeAnalysisRun(saved.id, saved.checkpoint_id, first && restartDeadline)
    if (!isCurrent()) return null
    if (now() >= deadline) {
      throw new Error('Your progress is saved. Resume again when the service is available.')
    }
    saved = response.data
    onUpdate(saved)
    first = false
  }
  if (!isCurrent()) return null
  throw new Error('Your plan is saved. Resume later to continue.')
}
