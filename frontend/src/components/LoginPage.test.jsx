import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

const loginWithGoogle = vi.fn()
vi.mock('../context/useAuth.js', () => ({ useAuth: () => ({ loginWithGoogle }) }))
vi.mock('./GoogleSignInButton.jsx', () => ({
  default: ({ onCredential }) => (
    <button onClick={() => onCredential('google-token')}>Continue with Google</button>
  ),
}))
import userEvent from '@testing-library/user-event'
import LoginPage from './LoginPage.jsx'

describe('LoginPage', () => {
  it('offers only Google sign-in', () => {
    render(<LoginPage />)
    expect(screen.getByRole('button', { name: 'Continue with Google' })).toBeInTheDocument()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
    expect(screen.queryByText(/forgot password/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/resend code/i)).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Back to home/ })).toHaveAttribute('href', '#/')
  })

  it('passes the Google credential to the authentication provider', async () => {
    render(<LoginPage />)
    await userEvent.click(screen.getByRole('button', { name: 'Continue with Google' }))
    expect(loginWithGoogle).toHaveBeenCalledWith('google-token')
  })
})
