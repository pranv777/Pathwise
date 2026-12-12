import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import SavedJobs from './SavedJobs'

const items = [
  {
    id: 1,
    status: 'saved',
    notes: 'ask Priya',
    job: {
      id: 'a',
      title: 'Backend Intern',
      company: 'Acme',
      location: 'Pune',
      url: 'https://a.test',
    },
  },
  {
    id: 2,
    status: 'applied',
    notes: '',
    job: { id: 'b', title: 'Data Intern', company: 'Globex', location: '', url: '' },
  },
]

const setup = (props = {}) => {
  const handlers = {
    onUpdate: vi.fn(),
    onRemove: vi.fn(),
    onAnalyze: vi.fn(),
    onNavigate: vi.fn(),
  }
  render(<SavedJobs items={items} {...handlers} {...props} />)
  return handlers
}

describe('SavedJobs', () => {
  it('shows an empty state that links to job search', async () => {
    const user = userEvent.setup()
    const h = setup({ items: [] })
    expect(screen.getByText('Nothing saved yet.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Find jobs' }))
    expect(h.onNavigate).toHaveBeenCalledWith('jobs')
  })

  it('lists jobs with counts per status', () => {
    setup()
    expect(screen.getByText('Backend Intern')).toBeInTheDocument()
    expect(screen.getByText('Pune')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'All (2)' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Saved (1)' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Offer (0)' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /View listing/ })).toHaveAttribute(
      'href',
      'https://a.test',
    )
    expect(screen.getAllByRole('link', { name: /View listing/ })).toHaveLength(1)
  })

  it('filters by status and explains an empty filter', async () => {
    const user = userEvent.setup()
    setup()
    await user.click(screen.getByRole('button', { name: 'Applied (1)' }))
    expect(screen.queryByText('Backend Intern')).not.toBeInTheDocument()
    expect(screen.getByText('Data Intern')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Offer (0)' }))
    expect(screen.getByText('No jobs with this status.')).toBeInTheDocument()
  })

  it('changes status', async () => {
    const user = userEvent.setup()
    const h = setup()
    await user.selectOptions(screen.getByLabelText('Status for Backend Intern'), 'interview')
    expect(h.onUpdate).toHaveBeenCalledWith(1, { status: 'interview' })
  })

  it('saves notes on blur only when they changed', async () => {
    const user = userEvent.setup()
    const h = setup()
    const box = screen.getByDisplayValue('ask Priya')
    await user.click(box)
    await user.tab()
    expect(h.onUpdate).not.toHaveBeenCalled()
    await user.type(box, ' tomorrow')
    await user.tab()
    expect(h.onUpdate).toHaveBeenCalledWith(1, { notes: 'ask Priya tomorrow' })
  })

  it('analyzes and removes a job', async () => {
    const user = userEvent.setup()
    const h = setup()
    await user.click(screen.getAllByRole('button', { name: /Analyze match/ })[0])
    expect(h.onAnalyze).toHaveBeenCalledWith(items[0].job)
    await user.click(screen.getAllByRole('button', { name: /Remove/ })[1])
    expect(h.onRemove).toHaveBeenCalledWith(2)
  })
})
