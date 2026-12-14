import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { initSentry } from './lib/sentry'
import { installStaleBuildReload } from './lib/staleBuild'
// Self-hosted Public Sans (variable, wght 100-900). Bundled by Vite so the SPA
// has no third-party font request at runtime — offline installs must not block
// on fonts.googleapis.com.
import '@fontsource-variable/public-sans'
// d3 marks itself side-effect free, so the bundler drops d3-transition, which
// adds .transition() and .interrupt() to selections as a side effect. Import
// it here, before the workspace tutorials mount (#1230).
import 'd3-transition'
import './index.css'
import App from './App.tsx'

initSentry()
installStaleBuildReload()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
