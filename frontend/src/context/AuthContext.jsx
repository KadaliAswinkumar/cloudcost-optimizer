/* eslint-disable react-refresh/only-export-components -- context pattern exports hook + provider */
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { api, authToken, UNAUTHORIZED_EVENT } from '../api/client'

const AuthContext = createContext(null)
const CURRENT_ORG_KEY = 'cloudcost_current_org'

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null)
  const [organizations, setOrganizations] = useState([])
  const [currentOrgId, setCurrentOrgId] = useState(() => localStorage.getItem(CURRENT_ORG_KEY))
  const [loading, setLoading] = useState(true)

  const applySession = useCallback((data) => {
    if (data.access_token) authToken.set(data.access_token)
    setUser(data.user)
    setOrganizations(data.organizations || [])
  }, [])

  const clearSession = useCallback(() => {
    authToken.clear()
    localStorage.removeItem('cloudcost_user')
    setUser(null)
    setOrganizations([])
  }, [])

  useEffect(() => {
    // Sessions from the old browser-only login carry no server token.
    localStorage.removeItem('cloudcost_user')
    if (!authToken.get()) {
      setLoading(false)
      return
    }
    api.auth
      .me()
      .then(({ data }) => applySession(data))
      .catch(() => clearSession())
      .finally(() => setLoading(false))
  }, [applySession, clearSession])

  useEffect(() => {
    window.addEventListener(UNAUTHORIZED_EVENT, clearSession)
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, clearSession)
  }, [clearSession])

  const login = useCallback(
    async (email, password) => {
      const { data } = await api.auth.login({ email, password })
      applySession(data)
      return data
    },
    [applySession],
  )

  const signup = useCallback(
    async (body) => {
      const { data } = await api.auth.signup(body)
      applySession(data)
      return data
    },
    [applySession],
  )

  const selectOrganization = useCallback((orgId) => {
    localStorage.setItem(CURRENT_ORG_KEY, orgId)
    setCurrentOrgId(orgId)
  }, [])

  const currentOrg = useMemo(
    () => organizations.find((o) => o.id === currentOrgId) || organizations[0] || null,
    [organizations, currentOrgId],
  )

  const value = {
    user,
    organizations,
    currentOrg,
    selectOrganization,
    login,
    signup,
    logout: clearSession,
    isAuthenticated: () => user !== null,
    loading,
  }

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth() {
  const context = useContext(AuthContext)
  if (!context) {
    throw new Error('useAuth must be used within AuthProvider')
  }
  return context
}
