import { describe, expect, it, vi } from 'vitest'
import { continuePreparation } from './workflow'

function setup(initial = {}) {
  let clock = 0
  let active = true
  const onUpdate = vi.fn()
  const api = { resumeAnalysisRun: vi.fn(), getAnalysisRun: vi.fn() }
  const run = { id: 'plan', checkpoint_id: 'a', status: 'ready', ...initial }
  const options = {
    onUpdate,
    now: () => clock,
    sleep: async (ms) => {
      clock += ms
    },
    isCurrent: () => active,
  }
  return {
    api,
    run,
    options,
    cancel: () => {
      active = false
    },
    time: () => clock,
  }
}

describe('saved workflow continuation', () => {
  it('waits before retrying and advances the latest checkpoint', async () => {
    const { api, run, options, time } = setup()
    api.resumeAnalysisRun
      .mockResolvedValueOnce({ data: { ...run, status: 'waiting', retry_after_seconds: 5 } })
      .mockResolvedValueOnce({ data: { ...run, checkpoint_id: 'b' } })
      .mockResolvedValueOnce({ data: { ...run, status: 'completed' } })
    expect((await continuePreparation(api, run, options)).status).toBe('completed')
    expect(time()).toBe(5000)
    expect(api.resumeAnalysisRun.mock.calls.map((call) => call[1])).toEqual(['a', 'a', 'b'])
  })

  it('sends no request after cancellation while waiting', async () => {
    const state = setup({ status: 'waiting', retry_after_seconds: 10 })
    state.options.sleep = async () => state.cancel()
    expect(await continuePreparation(state.api, state.run, state.options)).toBeNull()
    expect(state.api.resumeAnalysisRun).not.toHaveBeenCalled()
  })

  it('bounds waiting by the attempt deadline', async () => {
    const { api, run, options, time } = setup({ status: 'waiting', retry_after_seconds: 500 })
    options.maxDurationMs = 2000
    await expect(continuePreparation(api, run, options)).rejects.toThrow('progress is saved')
    expect(time()).toBe(2000)
    expect(api.resumeAnalysisRun).not.toHaveBeenCalled()
  })

  it('stops automatic continuation after permanent failure', async () => {
    const { api, run, options } = setup()
    api.resumeAnalysisRun.mockResolvedValue({ data: { ...run, status: 'failed' } })
    expect((await continuePreparation(api, run, options)).status).toBe('failed')
    expect(api.resumeAnalysisRun).toHaveBeenCalledTimes(1)
  })

  it('only restarts the deadline on the explicit first resume', async () => {
    const { api, run, options } = setup({ status: 'failed', deadline_at: '1969-01-01T00:00:00Z' })
    options.restartDeadline = true
    api.resumeAnalysisRun.mockResolvedValue({ data: { ...run, status: 'completed' } })
    await continuePreparation(api, run, options)
    expect(api.resumeAnalysisRun).toHaveBeenCalledWith('plan', 'a', true)
  })
})
