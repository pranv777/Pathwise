import { useEffect, useRef, useState } from 'react'
import axios from 'axios'
import { Loader2 } from 'lucide-react'
import { loadGoogleIdentity } from '../utils/googleIdentity.js'
import { friendlyError } from '../utils/errors.js'

export default function GoogleSignInButton({ onCredential }) {
  const container = useRef(null)
  const pending = useRef(false)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let active = true
    const element = container.current
    Promise.all([
      axios.get('/api/auth/google/config', { withCredentials: true }),
      loadGoogleIdentity(),
    ])
      .then(([response, google]) => {
        if (!active) return
        google.initialize({
          client_id: response.data.client_id,
          nonce: response.data.nonce,
          auto_select: false,
          callback: async ({ credential }) => {
            if (!active || pending.current) return
            pending.current = true
            setBusy(true)
            setError('')
            try {
              await onCredential(credential)
            } catch (err) {
              if (active)
                setError(friendlyError(err, 'Could not complete Google sign-in. Please try again.'))
            } finally {
              pending.current = false
              if (active) setBusy(false)
            }
          },
        })
        google.renderButton(element, {
          theme: 'outline',
          size: 'large',
          text: 'continue_with',
          width: 260,
        })
      })
      .catch((err) => {
        if (!active) return
        setError(
          err.response?.data?.detail ||
            'Could not load Google sign-in. Check your connection and try again.',
        )
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
      element?.replaceChildren()
    }
  }, [onCredential, attempt])

  return (
    <div className="space-y-3">
      {loading && (
        <p role="status" className="flex items-center justify-center gap-2 text-sm text-muted">
          <Loader2 size={16} className="animate-spin" />
          Loading Google sign-in…
        </p>
      )}
      <div ref={container} className={busy ? 'hidden' : 'flex justify-center'} />
      {busy && (
        <p role="status" className="flex items-center justify-center gap-2 text-sm text-muted">
          <Loader2 size={16} className="animate-spin" />
          Verifying your Google account…
        </p>
      )}
      {error && (
        <div role="alert" className="space-y-2 text-sm text-signal-red">
          <p>{error}</p>
          <button
            type="button"
            className="btn-secondary"
            onClick={() => {
              setLoading(true)
              setError('')
              setAttempt((value) => value + 1)
            }}
          >
            Try again
          </button>
        </div>
      )}
    </div>
  )
}
