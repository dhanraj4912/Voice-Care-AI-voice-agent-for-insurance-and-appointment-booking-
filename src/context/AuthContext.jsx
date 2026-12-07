import { createContext, useContext, useState } from 'react'

const AuthContext = createContext(null)

// Read the saved login before the first render, so a page refresh keeps you signed in.
function savedSession() {
  try {
    const token = sessionStorage.getItem('vc_token')
    const user = JSON.parse(sessionStorage.getItem('vc_user'))
    if (token && user) return { token, user }
  } catch {
    // corrupted storage: treat as signed out
  }
  return { token: null, user: null }
}

export function AuthProvider({ children }) {
  const [session, setSession] = useState(savedSession)
  const { user, token } = session

  // The token is attached to requests in services/api.js, straight from sessionStorage.
  const login = (userData, tokenData) => {
    sessionStorage.setItem('vc_token', tokenData)
    sessionStorage.setItem('vc_user', JSON.stringify(userData))
    setSession({ user: userData, token: tokenData })
  }

  const logout = () => {
    sessionStorage.removeItem('vc_token')
    sessionStorage.removeItem('vc_user')
    setSession({ user: null, token: null })
  }

  return (
    <AuthContext.Provider value={{ user, token, login, logout, loading: false, isAdmin: user?.role === 'admin', isPatient: user?.role === 'patient' }}>
      {children}
    </AuthContext.Provider>
  )
}

export const useAuth = () => useContext(AuthContext)
