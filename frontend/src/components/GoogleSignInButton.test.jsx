import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import axios from 'axios'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { loadGoogleIdentity } from '../utils/googleIdentity.js'
import GoogleSignInButton from './GoogleSignInButton.jsx'

vi.mock('axios', () => ({ default: { get: vi.fn() } }))
vi.mock('../utils/googleIdentity.js', () => ({ loadGoogleIdentity: vi.fn() }))
const sdk = { initialize: vi.fn(), renderButton: vi.fn() }
const mockAxios = vi.mocked(axios)
const mockLoad = vi.mocked(loadGoogleIdentity)

beforeEach(() => {
  vi.clearAllMocks()
  mockAxios.get.mockResolvedValue({ data: { client_id: 'google-client', nonce: 'browser-nonce' } })
  mockLoad.mockResolvedValue(sdk)
})

describe('GoogleSignInButton', () => {
  it('binds the server nonce and client ID to the official Google button', async () => {
    const onCredential = vi.fn().mockResolvedValue(undefined)
    render(<GoogleSignInButton onCredential={onCredential} />)
    await waitFor(() => expect(sdk.renderButton).toHaveBeenCalled())
    expect(sdk.initialize).toHaveBeenCalledWith(
      expect.objectContaining({
        client_id: 'google-client',
        nonce: 'browser-nonce',
        auto_select: false,
      }),
    )
    await act(async () => {
      await sdk.initialize.mock.calls[0][0].callback({ credential: 'signed-token' })
    })
    expect(onCredential).toHaveBeenCalledWith('signed-token')
  })

  it('reports configuration failure and retries', async () => {
    mockAxios.get.mockRejectedValueOnce({
      response: { data: { detail: 'Google sign-in is not configured.' } },
    })
    render(<GoogleSignInButton onCredential={vi.fn()} />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Google sign-in is not configured.')
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(sdk.renderButton).toHaveBeenCalled())
  })

  it('reports authentication errors', async () => {
    const onCredential = vi
      .fn()
      .mockRejectedValue({ response: { status: 403, data: { detail: 'Account suspended.' } } })
    render(<GoogleSignInButton onCredential={onCredential} />)
    await waitFor(() => expect(sdk.initialize).toHaveBeenCalled())
    await act(async () => {
      await sdk.initialize.mock.calls[0][0].callback({ credential: 'token' })
    })
    expect(screen.getByRole('alert')).toHaveTextContent('Account suspended.')
  })
})
