import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'

// Follow the system light/dark setting.
const dark = window.matchMedia('(prefers-color-scheme: dark)')
const apply = () => document.documentElement.classList.toggle('dark', dark.matches)
apply()
dark.addEventListener('change', apply)

const root = document.getElementById('root')
if (!root) throw new Error('index.html is missing <div id="root">')
createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
