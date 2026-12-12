import { useCallback, useState } from 'react'
import { Trash2 } from 'lucide-react'
import api from '../api/client.js'
import GoogleSignInButton from './GoogleSignInButton.jsx'

export default function DeleteAccountButton({ onDeleted }) {
  const [confirming, setConfirming] = useState(false)
  const [busy, setBusy] = useState(false)
  const remove = useCallback(
    async (credential) => {
      setBusy(true)
      try {
        await api.deleteAccount(credential)
        await onDeleted()
      } finally {
        setBusy(false)
      }
    },
    [onDeleted],
  )

  if (!confirming) {
    return (
      <button
        type="button"
        onClick={() => setConfirming(true)}
        className="inline-flex items-center gap-1.5 text-xs text-muted hover:text-signal-red"
      >
        <Trash2 size={13} /> Delete my account
      </button>
    )
  }

  return (
    <div className="panel p-4 space-y-3 max-w-sm">
      <p className="text-sm">
        This permanently deletes your account, resume data and history. Continue with your Google
        account to confirm deletion.
      </p>
      <GoogleSignInButton onCredential={remove} />
      <button
        type="button"
        onClick={() => setConfirming(false)}
        disabled={busy}
        className="px-3 py-1.5 rounded-md border border-hairline text-sm"
      >
        Cancel
      </button>
    </div>
  )
}
