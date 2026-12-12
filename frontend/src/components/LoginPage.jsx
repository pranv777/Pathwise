import { useAuth } from '../context/useAuth.js'
import GoogleSignInButton from './GoogleSignInButton.jsx'

export default function LoginPage() {
  const { loginWithGoogle } = useAuth()
  return (
    <div className="min-h-screen flex items-center justify-center bg-paper px-4">
      <div className="panel p-8 w-full max-w-sm space-y-6 text-center">
        <a href="#/" className="block text-left text-xs text-muted hover:text-ink">
          ← Back to home
        </a>
        <div>
          <h1 className="font-display text-xl font-semibold">Pathwise</h1>
          <p className="text-sm text-muted mt-2">
            Sign in with Google to continue to your placement dashboard.
          </p>
        </div>
        <GoogleSignInButton onCredential={loginWithGoogle} />
        <p className="text-xs text-muted">Your first sign-in creates your Pathwise account.</p>
      </div>
    </div>
  )
}
