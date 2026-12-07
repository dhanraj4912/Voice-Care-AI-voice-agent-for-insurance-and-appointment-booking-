import React from 'react'
import ReactDOM from 'react-dom/client'
import './services/api'   // registers the login-token interceptors before anything renders
import App from './App.jsx'
import './index.css'

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
)
