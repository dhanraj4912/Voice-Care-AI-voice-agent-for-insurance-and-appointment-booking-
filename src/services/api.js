import axios from 'axios'

const api = axios.create({ baseURL: '/api' })

// Send the login token with every request, whether a page uses `api` or plain axios.
const attachToken = (config) => {
  const token = sessionStorage.getItem('vc_token')
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
}

// An expired or missing token means the session is over: go back to the login page.
const handleAuthError = (error) => {
  const url = error.config?.url || ''
  if (error.response?.status === 401 && !url.includes('/auth/login')) {
    sessionStorage.removeItem('vc_token')
    sessionStorage.removeItem('vc_user')
    if (window.location.pathname !== '/login') window.location.assign('/login')
  }
  return Promise.reject(error)
}

for (const client of [axios, api]) {
  client.interceptors.request.use(attachToken)
  client.interceptors.response.use((response) => response, handleAuthError)
}

export const patientAPI = {
  list: () => api.get('/patients/'),
  search: (q) => api.get('/patients/search', { params: { q } }),
  get: (id) => api.get(`/patients/${id}`),
  create: (data) => api.post('/patients/', data),
  delete: (id) => api.delete(`/patients/${id}`)
}

export const doctorAPI = {
  list: () => api.get('/doctors/'),
  bySpecialization: (s) => api.get(`/doctors/specialization/${encodeURIComponent(s)}`)
}

export const appointmentAPI = {
  list: () => api.get('/appointments/'),
  byPatient: (pid) => api.get(`/appointments/patient/${pid}`),
  book: (data) => api.post('/appointments/', data),
  slots: (data) => api.post('/appointments/available-slots', data),
  update: (id, data) => api.patch(`/appointments/${id}`, data),
  patientApprove: (id, action) => api.patch(`/appointments/patient-approve/${id}?action=${action}`)
}

export const insuranceAPI = {
  byPatient: (pid) => api.get(`/insurance/patient/${pid}`),
  add: (data) => api.post('/insurance/', data),
  verify: (data) => api.post('/insurance/verify', data)
}

export const voiceAPI = {
  startSession: (patientId = null) => {
    const url = patientId
      ? `/voice/session/start?patient_id=${patientId}`
      : '/voice/session/start'
    return api.post(url)
  },
  // Both replies carry { response, tools }: the tools the backend ran for that reply.
  chat: (data) => api.post('/voice/chat', data),
  // Returns { transcript, response, tools } as JSON.
  voiceChat: (sessionId, audioBlob) => {
    const form = new FormData()
    form.append('audio', audioBlob, 'recording.webm')
    return api.post(`/voice/voice-chat?session_id=${sessionId}`, form)
  },
  endSession: (sid) => api.delete(`/voice/session/${sid}`)
}

// Which card on the agents panel each backend tool belongs to.
const AGENT_TOOLS = {
  check_insurance:      1,
  lookup_patient:       1,
  get_doctors:          2,
  get_available_slots:  2,
  book_appointment:     3,
  get_appointments:     3,
}

// Turn the tool calls reported for one reply into { agentId: log line }
// for the cards that really did something. Unused cards stay idle.
export function agentActivity(tools = []) {
  const logs = {}
  for (const tool of tools) {
    const id = AGENT_TOOLS[tool.name]
    if (id) logs[id] = tool.summary
  }
  return logs
}
