import { useEffect } from 'react'
import {
  Navigate,
  Route,
  RouterProvider,
  createBrowserRouter,
  createRoutesFromElements,
} from 'react-router-dom'
import { authApi } from './services/api'
import { applyTheme, normalizeThemeName } from './theme'
import { useAuthStore } from './stores/authStore'
import { useThemeStore } from './stores/themeStore'
import Login from './pages/Login'
import Register from './pages/Register'
import WorkspaceOverview from './pages/WorkspaceOverview'
import BinView from './pages/BinView'
import JournalView from './pages/JournalView'
import EntryReader from './pages/EntryReader'
import EntryEditor from './pages/EntryEditor'
import Help from './pages/Help'
import AdminDashboard from './pages/AdminDashboard'
import AppLayout from './components/AppLayout'

function RequireAuth({ children }: { children: React.ReactNode }) {
  const token = useAuthStore((s) => s.token)
  return token ? <>{children}</> : <Navigate to="/login" replace />
}

// A data router (not <BrowserRouter>) so pages can use useBlocker - the entry
// editor commits its draft before letting a navigation through.
const router = createBrowserRouter(
  createRoutesFromElements(
    <>
      <Route path="/login" element={<Login />} />
      <Route path="/register" element={<Register />} />
      <Route
        element={
          <RequireAuth>
            <AppLayout />
          </RequireAuth>
        }
      >
        <Route path="/" element={<WorkspaceOverview />} />
        <Route path="/bin" element={<BinView />} />
        <Route path="/help" element={<Help />} />
        <Route path="/admin" element={<AdminDashboard />} />
        <Route path="/journals/:journalId" element={<JournalView />} />
        <Route path="/entries/:entryId" element={<EntryReader />} />
        <Route path="/entries/:entryId/edit" element={<EntryEditor />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </>,
  ),
)

export default function App() {
  const token = useAuthStore((s) => s.token)
  const setPrivilegedMode = useAuthStore((s) => s.setPrivilegedMode)
  const setIsAdmin = useAuthStore((s) => s.setIsAdmin)
  const theme = useThemeStore((s) => s.theme)
  const setTheme = useThemeStore((s) => s.setTheme)

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.altKey && e.key === 'Enter') {
        e.preventDefault()
        const pywebview = (window as any).pywebview
        if (pywebview?.api?.toggle_fullscreen) {
          pywebview.api.toggle_fullscreen()
        } else if (document.fullscreenElement) {
          document.exitFullscreen()
        } else {
          document.documentElement.requestFullscreen()
        }
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [])

  useEffect(() => {
    applyTheme(theme)
  }, [theme])

  useEffect(() => {
    if (!token) return

    let isActive = true
    authApi.getPreferences()
      .then((response) => {
        if (!isActive) return
        setTheme(normalizeThemeName(response.data.theme))
      })
      .catch(() => undefined)

    return () => {
      isActive = false
    }
  }, [token, setTheme])

  useEffect(() => {
    if (!token) return

    let isActive = true
    authApi.getPrivilegedStatus()
      .then((response) => {
        if (!isActive) return
        setPrivilegedMode(response.data.is_privileged)
      })
      .catch(() => setPrivilegedMode(false))

    return () => {
      isActive = false
    }
  }, [token, setPrivilegedMode])

  useEffect(() => {
    if (!token) return

    let isActive = true
    authApi.me()
      .then((response) => {
        if (!isActive) return
        setIsAdmin(response.data.is_admin)
      })
      .catch(() => setIsAdmin(false))

    return () => {
      isActive = false
    }
  }, [token, setIsAdmin])

  return <RouterProvider router={router} />
}
