import { useCallback, useEffect, useMemo, useState } from 'react'
import axios from 'axios'
import { AuthContext } from './context.js'

const opts = { withCredentials: true }

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    axios
      .get('/api/auth/me', opts)
      .then((res) => setUser(res.data))
      .catch(() => setUser(null))
      .finally(() => setLoading(false))
  }, [])

  const loginWithGoogle = useCallback(async (credential) => {
    const res = await axios.post('/api/auth/google', { credential }, opts)
    setUser(res.data.user)
  }, [])

  const logout = useCallback(async () => {
    await axios.post('/api/auth/logout', {}, opts).catch(() => {})
    window.google?.accounts?.id?.disableAutoSelect?.()
    setUser(null)
  }, [])

  const value = useMemo(
    () => ({ user, loading, loginWithGoogle, logout }),
    [user, loading, loginWithGoogle, logout],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
