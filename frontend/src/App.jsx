import { lazy, Suspense } from 'react'
import { Routes, Route, Navigate } from 'react-router-dom'
import { AuthProvider } from './context/AuthContext'
import Layout from './components/Layout'
import ErrorBoundary from './components/ErrorBoundary'
import ProtectedRoute from './components/ProtectedRoute'
import ScrollToTop from './components/ScrollToTop'
import Landing from './pages/Landing'
import Login from './pages/Login'
import Signup from './pages/Signup'

const Dashboard = lazy(() => import('./pages/Dashboard'))
const Recommendations = lazy(() => import('./pages/Recommendations'))
const InstanceFinder = lazy(() => import('./pages/InstanceFinder'))
const PriceComparison = lazy(() => import('./pages/PriceComparison'))
const CostCalculator = lazy(() => import('./pages/CostCalculator'))
const CloudCostAI = lazy(() => import('./pages/CloudCostAI'))
const SpotIntelligence = lazy(() => import('./pages/SpotIntelligence'))
const InfraIntelligence = lazy(() => import('./pages/InfraIntelligence'))
const FinOpsIntelligence = lazy(() => import('./pages/FinOpsIntelligence'))
const SavingsReadiness = lazy(() => import('./pages/SavingsReadiness'))
const PrivacyPolicy = lazy(() => import('./pages/PrivacyPolicy'))
const TermsOfService = lazy(() => import('./pages/TermsOfService'))
const SupportCenter = lazy(() => import('./pages/SupportCenter'))
const SavingsReport = lazy(() => import('./pages/SavingsReport'))
const Leads = lazy(() => import('./pages/Leads'))
const SafeFixes = lazy(() => import('./pages/SafeFixes'))

function PageLoader() {
  return (
    <div className="min-h-[40vh] flex items-center justify-center">
      <div className="w-8 h-8 rounded-full border-2 border-slate-700 border-t-primary-500 animate-spin" />
    </div>
  )
}

function App() {
  return (
    <ErrorBoundary>
      <AuthProvider>
        <ScrollToTop />
        <Suspense fallback={<PageLoader />}>
        <Routes>
          {/* Public Routes */}
          <Route path="/" element={<Landing />} />
          <Route path="/login" element={<Login />} />
          <Route path="/signup" element={<Signup />} />
          <Route path="/privacy" element={<PrivacyPolicy />} />
          <Route path="/terms" element={<TermsOfService />} />
          <Route path="/support" element={<SupportCenter />} />
          <Route path="/report/:token" element={<SavingsReport />} />
          
          {/* Protected Routes - All inside Layout */}
          <Route path="/dashboard" element={
            <ProtectedRoute>
              <Layout>
                <Dashboard />
              </Layout>
            </ProtectedRoute>
          } />
          <Route path="/ai" element={
            <ProtectedRoute>
              <Layout>
                <CloudCostAI />
              </Layout>
            </ProtectedRoute>
          } />
          <Route path="/spot-intelligence" element={
            <ProtectedRoute>
              <Layout>
                <SpotIntelligence />
              </Layout>
            </ProtectedRoute>
          } />
          <Route path="/infra-intelligence" element={
            <ProtectedRoute>
              <Layout>
                <InfraIntelligence />
              </Layout>
            </ProtectedRoute>
          } />
          <Route path="/finops" element={
            <ProtectedRoute>
              <Layout>
                <FinOpsIntelligence />
              </Layout>
            </ProtectedRoute>
          } />
          <Route path="/readiness" element={
            <ProtectedRoute>
              <Layout>
                <SavingsReadiness />
              </Layout>
            </ProtectedRoute>
          } />
          <Route path="/recommendations" element={
            <ProtectedRoute>
              <Layout>
                <Recommendations />
              </Layout>
            </ProtectedRoute>
          } />
          <Route path="/instances" element={
            <ProtectedRoute>
              <Layout>
                <InstanceFinder />
              </Layout>
            </ProtectedRoute>
          } />
          <Route path="/compare" element={
            <ProtectedRoute>
              <Layout>
                <PriceComparison />
              </Layout>
            </ProtectedRoute>
          } />
          <Route path="/fixes" element={
            <ProtectedRoute>
              <Layout>
                <SafeFixes />
              </Layout>
            </ProtectedRoute>
          } />
          <Route path="/leads" element={
            <ProtectedRoute>
              <Layout>
                <Leads />
              </Layout>
            </ProtectedRoute>
          } />
          <Route path="/calculator" element={
            <ProtectedRoute>
              <Layout>
                <CostCalculator />
              </Layout>
            </ProtectedRoute>
          } />

          {/* Catch all - redirect to landing */}
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
        </Suspense>
      </AuthProvider>
    </ErrorBoundary>
  )
}

export default App
