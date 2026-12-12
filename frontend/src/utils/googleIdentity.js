let sdkPromise

export function loadGoogleIdentity() {
  if (window.google?.accounts?.id) return Promise.resolve(window.google.accounts.id)
  if (!sdkPromise) {
    sdkPromise = new Promise((resolve, reject) => {
      const script = document.createElement('script')
      script.src = 'https://accounts.google.com/gsi/client'
      script.async = true
      script.onload = () => {
        if (window.google?.accounts?.id) {
          resolve(window.google.accounts.id)
        } else {
          script.remove()
          sdkPromise = null
          reject(new Error('Google sign-in did not load.'))
        }
      }
      script.onerror = () => {
        script.remove()
        sdkPromise = null
        reject(new Error('Google sign-in did not load.'))
      }
      document.head.appendChild(script)
    })
  }
  return sdkPromise
}
