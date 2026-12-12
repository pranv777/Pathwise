import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import api from '../api/client.js'
import DeleteAccountButton from './DeleteAccountButton.jsx'

vi.mock('../api/client.js', () => ({ default: { deleteAccount: vi.fn() } }))
vi.mock('./GoogleSignInButton.jsx', () => ({
  default: ({ onCredential }) => (
    <button onClick={() => onCredential('fresh-google-token')}>Continue with Google</button>
  ),
}))

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(api.deleteAccount).mockResolvedValue(/** @type {any} */ ({}))
})

describe('DeleteAccountButton', () => {
  it('requires Google confirmation and supports cancellation', async () => {
    render(<DeleteAccountButton onDeleted={vi.fn()} />)
    await userEvent.click(screen.getByRole('button', { name: 'Delete my account' }))
    expect(screen.getByRole('button', { name: 'Continue with Google' })).toBeInTheDocument()
    expect(screen.queryByPlaceholderText('Password')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('button', { name: 'Continue with Google' })).not.toBeInTheDocument()
    expect(api.deleteAccount).not.toHaveBeenCalled()
  })

  it('deletes using a fresh Google credential', async () => {
    const onDeleted = vi.fn()
    render(<DeleteAccountButton onDeleted={onDeleted} />)
    await userEvent.click(screen.getByRole('button', { name: 'Delete my account' }))
    await userEvent.click(screen.getByRole('button', { name: 'Continue with Google' }))
    await waitFor(() => expect(onDeleted).toHaveBeenCalled())
    expect(api.deleteAccount).toHaveBeenCalledWith('fresh-google-token')
  })
})
