import axios from 'axios'

// In dev: same origin + Vite proxy → backend (no CORS).
// Production: prefer VITE_API_URL at build time; if unset, use the deployed Render API.
// Override via GitHub repo variable VITE_API_URL in the Pages workflow.
const DEFAULT_PRODUCTION_API = 'https://cloudcost-api-3uy5.onrender.com'
const API_BASE_URL =
  (import.meta.env.VITE_API_URL && String(import.meta.env.VITE_API_URL).trim()) ||
  (import.meta.env.DEV ? '' : DEFAULT_PRODUCTION_API)

if (import.meta.env.DEV) {
  console.info('[api] baseURL:', API_BASE_URL || '(same-origin → Vite proxy)')
}

// No default Content-Type: axios sets JSON for plain objects, and a forced JSON header
// would make it serialize FormData uploads to JSON and drop the file.
const apiClient = axios.create({
  baseURL: API_BASE_URL,
})

const TOKEN_KEY = 'cloudcost_token'
export const UNAUTHORIZED_EVENT = 'cloudcost:unauthorized'

export const authToken = {
  get: () => localStorage.getItem(TOKEN_KEY),
  set: (token) => localStorage.setItem(TOKEN_KEY, token),
  clear: () => localStorage.removeItem(TOKEN_KEY),
}

apiClient.interceptors.request.use((config) => {
  const token = authToken.get()
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

apiClient.interceptors.response.use(
  (response) => response,
  (error) => {
    const isAuthCall = String(error.config?.url || '').includes('/api/v1/auth/')
    if (error.response?.status === 401 && !isAuthCall && authToken.get()) {
      authToken.clear()
      window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
    }
    return Promise.reject(error)
  },
)

const intelligenceOrgBase = (orgId) => `/api/v1/intelligence/organizations/${orgId}`

// API endpoints
export const api = {
  // Direct axios methods
  get: (url, config) => apiClient.get(url, config),
  post: (url, data, config) => apiClient.post(url, data, config),
  
  // Health
  health: () => apiClient.get('/health'),

  auth: {
    signup: (body) => apiClient.post('/api/v1/auth/signup', body),
    login: (body) => apiClient.post('/api/v1/auth/login', body),
    me: () => apiClient.get('/api/v1/auth/me'),
  },
  
  // Instances (AWS)
  getInstances: (params) => apiClient.get('/api/v1/instances', { params }),
  getInstanceDetails: (instanceType) => apiClient.get(`/api/v1/instances/${instanceType}`),
  
  // Pricing
  getOnDemandPricing: (instanceType, region) => 
    apiClient.get(`/api/v1/pricing/on-demand/${instanceType}`, { params: { region } }),
  getSpotPricing: (instanceType, region) => 
    apiClient.get(`/api/v1/pricing/spot/${instanceType}`, { params: { region } }),
  comparePricing: (instanceType, region) => 
    apiClient.get(`/api/v1/pricing/compare/${instanceType}`, { params: { region } }),
  calculateCost: (params) => 
    apiClient.post('/api/v1/pricing/calculate', null, { params }),
  
  // Recommendations
  getRecommendations: (data) => apiClient.post('/api/v1/recommendations', data),
  getQuickRecommendation: (data) => apiClient.post('/api/v1/recommendations/quick', data),
  
  // Multi-Cloud
  getMulticloudRecommendations: (data) => 
    apiClient.post('/api/v1/multicloud/recommendations', data),
  getMulticloudInstances: (params) => 
    apiClient.get('/api/v1/multicloud/instances', { params }),
  findEquivalentInstances: (instanceType, provider) => 
    apiClient.get(`/api/v1/multicloud/compare/${instanceType}`, { params: { provider } }),
  compareCloudPricing: (vcpus, memoryGb) => 
    apiClient.get('/api/v1/multicloud/pricing/compare', { 
      params: { vcpus, memory_gb: memoryGb } 
    }),
  getProviders: () => apiClient.get('/api/v1/multicloud/providers'),

  /** FinOps / FOCUS-style dashboard (demo or live when billing connectors are configured) */
  getFinopsDashboard: (params) =>
    apiClient.get('/api/v1/finops/dashboard', { params }),
  getFinopsRecommendations: (organizationSlug) =>
    apiClient.get('/api/v1/finops/recommendations', { params: { organization_slug: organizationSlug } }),
  acceptFinopsRecommendation: (recommendationId, body) =>
    apiClient.post(`/api/v1/finops/recommendations/${recommendationId}/accept`, body),
  markFinopsRecommendationInProgress: (recommendationId, body) =>
    apiClient.post(`/api/v1/finops/recommendations/${recommendationId}/in-progress`, body),
  implementFinopsRecommendation: (recommendationId, body) =>
    apiClient.post(`/api/v1/finops/recommendations/${recommendationId}/implemented`, body),
  verifyFinopsRecommendation: (recommendationId, body) =>
    apiClient.post(`/api/v1/finops/recommendations/${recommendationId}/verify`, body),
  rollbackFinopsRecommendation: (recommendationId, body) =>
    apiClient.post(`/api/v1/finops/recommendations/${recommendationId}/rollback`, body),
  dismissFinopsRecommendation: (recommendationId, body) =>
    apiClient.post(`/api/v1/finops/recommendations/${recommendationId}/dismiss`, body),
  listFinopsOnboardingSources: (organizationSlug) =>
    apiClient.get('/api/v1/finops/onboarding/sources', { params: { organization_slug: organizationSlug } }),
  upsertFinopsOnboardingSource: (body) =>
    apiClient.post('/api/v1/finops/onboarding/sources', body),
  getFinopsOnboardingHealth: (organizationSlug) =>
    apiClient.get('/api/v1/finops/onboarding/health', { params: { organization_slug: organizationSlug } }),
  getFinopsWeeklyDigest: (organizationSlug) =>
    apiClient.get('/api/v1/finops/growth/weekly-digest', { params: { organization_slug: organizationSlug } }),
  getFinopsLeaderboard: () => apiClient.get('/api/v1/finops/growth/leaderboard'),
  getFinopsWhatIf: (body) => apiClient.post('/api/v1/finops/growth/what-if', body),
  getFinopsAnomalies: (organizationSlug, includeResolved = false) =>
    apiClient.get('/api/v1/finops/anomalies', {
      params: { organization_slug: organizationSlug, include_resolved: includeResolved },
    }),
  acknowledgeFinopsAnomaly: (anomalyId, body) =>
    apiClient.post(`/api/v1/finops/anomalies/${anomalyId}/acknowledge`, body),
  getFinopsInvestorKpis: (organizationSlug) =>
    apiClient.get('/api/v1/finops/investor/kpis', { params: { organization_slug: organizationSlug } }),
  getFinopsInvestorReport: (organizationSlug) =>
    apiClient.get('/api/v1/finops/investor/report', { params: { organization_slug: organizationSlug } }),
  exportFinopsInvestorReport: (organizationSlug) =>
    apiClient.get('/api/v1/finops/investor/report/export', {
      params: { organization_slug: organizationSlug },
      responseType: 'blob',
    }),
  getFinopsForecast: (organizationSlug, months = 6) =>
    apiClient.get('/api/v1/finops/forecast', { params: { organization_slug: organizationSlug, months } }),
  getFinopsCommitmentOptimizer: (organizationSlug) =>
    apiClient.get('/api/v1/finops/commitment/optimizer', { params: { organization_slug: organizationSlug } }),
  getFinopsExecutiveNarrative: (organizationSlug) =>
    apiClient.get('/api/v1/finops/executive/narrative', { params: { organization_slug: organizationSlug } }),
  createFinopsCopilotPlan: (body) => apiClient.post('/api/v1/finops/copilot/plan', body),
  runFinopsCopilotExecute: (body) => apiClient.post('/api/v1/finops/copilot/execute', body),
  evaluateFinopsPolicy: (body) => apiClient.post('/api/v1/finops/policies/validate', body),
  calculateFinopsUnitEconomics: (body) => apiClient.post('/api/v1/finops/unit-economics', body),

  billing: {
    listImports: (organizationSlug) =>
      apiClient.get('/api/v1/finops/billing/imports', { params: { organization_slug: organizationSlug } }),
    upload: (organizationSlug, file) => {
      const form = new FormData()
      form.append('file', file)
      return apiClient.post('/api/v1/finops/billing/upload', form, {
        params: { organization_slug: organizationSlug },
        timeout: 10 * 60 * 1000,
      })
    },
    importFromS3: (organizationSlug, body) =>
      apiClient.post('/api/v1/finops/billing/s3-import', body, {
        params: { organization_slug: organizationSlug },
        timeout: 15 * 60 * 1000,
      }),
    deleteImport: (organizationSlug, importId) =>
      apiClient.delete(`/api/v1/finops/billing/imports/${importId}`, {
        params: { organization_slug: organizationSlug },
      }),
  },

  savings: {
    /** Public: fields is a plain object; file is optional. */
    requestScan: (fields, file) => {
      const form = new FormData()
      Object.entries(fields).forEach(([k, v]) => form.append(k, v ?? ''))
      if (file) form.append('file', file)
      return apiClient.post('/api/v1/savings-scan/requests', form, { timeout: 5 * 60 * 1000 })
    },
    getReport: (token) => apiClient.get(`/api/v1/savings-scan/reports/${encodeURIComponent(token)}`),
    createOrgReport: (organizationSlug) =>
      apiClient.post('/api/v1/finops/savings-report', null, { params: { organization_slug: organizationSlug } }),
    listLeads: (status) => apiClient.get('/api/v1/admin/leads', { params: status ? { status } : {} }),
    updateLead: (leadId, body) => apiClient.patch(`/api/v1/admin/leads/${leadId}`, body),
    attachLeadReport: (leadId, file) => {
      const form = new FormData()
      form.append('file', file)
      return apiClient.post(`/api/v1/admin/leads/${leadId}/report`, form, { timeout: 5 * 60 * 1000 })
    },
  },

  // CloudCost AI™
  getAIRecommendations: (data) => 
    apiClient.post('/api/v1/ai/recommend', data),
  getWorkloadTypes: () => 
    apiClient.get('/api/v1/ai/workload-types'),
  
  // Conversational AI (Chat)
  chatWithAI: (data) => 
    apiClient.post('/api/v1/ai/chat', data),
  getChatSuggestions: (workloadType = 'general') => 
    apiClient.get('/api/v1/ai/suggestions', { params: { workload_type: workloadType } }),
  
  // Spot Intelligence™
  analyzeSpotInstance: (data) => 
    apiClient.post('/api/v1/spot-intelligence/analyze', data),
  compareSpotProviders: (data) => 
    apiClient.post('/api/v1/spot-intelligence/compare', data),
  quickSpotCheck: (provider, instanceType) => 
    apiClient.get('/api/v1/spot-intelligence/quick-check', { 
      params: { provider, instance_type: instanceType } 
    }),

  // Infrastructure Intelligence (orgs, connectors, async scans, findings, reports)
  intelligence: {
    createOrganization: (body) => apiClient.post('/api/v1/intelligence/organizations', body),
    getOrganization: (orgId) => apiClient.get(`/api/v1/intelligence/organizations/${orgId}`),
    listConnectors: (orgId) => apiClient.get(`${intelligenceOrgBase(orgId)}/connectors`),
    createConnector: (orgId, body) => apiClient.post(`${intelligenceOrgBase(orgId)}/connectors`, body),
    triggerScan: (orgId, connectorId, body) =>
      apiClient.post(
        `${intelligenceOrgBase(orgId)}/connectors/${connectorId}/scans`,
        body ?? {},
      ),
    listScans: (orgId, params) => apiClient.get(`${intelligenceOrgBase(orgId)}/scans`, { params }),
    getScan: (orgId, scanId) => apiClient.get(`${intelligenceOrgBase(orgId)}/scans/${scanId}`),
    getScanCostSummary: (orgId, scanId) =>
      apiClient.get(`${intelligenceOrgBase(orgId)}/scans/${scanId}/cost-summary`),
    getOptimizationBrief: (orgId, scanId) =>
      apiClient.get(`${intelligenceOrgBase(orgId)}/scans/${scanId}/optimization-brief`),
    listFindings: (orgId, params) => apiClient.get(`${intelligenceOrgBase(orgId)}/findings`, { params }),
    createReport: (orgId, body) => apiClient.post(`${intelligenceOrgBase(orgId)}/reports`, body),
    exportReport: (orgId, reportId) =>
      apiClient.get(`${intelligenceOrgBase(orgId)}/reports/${reportId}/export`, { responseType: 'blob' }),
  },

  // Safe fixes (plan, dry run, approve, apply, roll back)
  fixes: {
    catalog: () => apiClient.get('/api/v1/intelligence/remediation/catalog'),
    list: (orgId) => apiClient.get(`${intelligenceOrgBase(orgId)}/actions`),
    get: (orgId, actionId) => apiClient.get(`${intelligenceOrgBase(orgId)}/actions/${actionId}`),
    create: (orgId, findingId) => apiClient.post(`${intelligenceOrgBase(orgId)}/actions`, { finding_id: findingId }),
    dryRun: (orgId, actionId) => apiClient.post(`${intelligenceOrgBase(orgId)}/actions/${actionId}/dry-run`),
    approve: (orgId, actionId, note) =>
      apiClient.post(`${intelligenceOrgBase(orgId)}/actions/${actionId}/approve`, { note: note || null }),
    execute: (orgId, actionId) => apiClient.post(`${intelligenceOrgBase(orgId)}/actions/${actionId}/execute`),
    rollback: (orgId, actionId, note) =>
      apiClient.post(`${intelligenceOrgBase(orgId)}/actions/${actionId}/rollback`, { note: note || null }),
    cancel: (orgId, actionId) => apiClient.post(`${intelligenceOrgBase(orgId)}/actions/${actionId}/cancel`, {}),
  },
}

export default apiClient

