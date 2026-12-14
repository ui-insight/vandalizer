// QA-only Vite launcher: keep the audited frontend on its own port and API.
// This does not change the application's normal development configuration.
import { defineConfig, mergeConfig } from 'vite'
import baseConfig from '../vite.config'

export default defineConfig(({ command, mode, isSsrBuild, isPreview }) => {
  const resolvedBase = typeof baseConfig === 'function'
    ? baseConfig({ command, mode, isSsrBuild, isPreview })
    : baseConfig

  return mergeConfig(resolvedBase, {
    server: {
      host: '127.0.0.1',
      port: 5174,
      strictPort: true,
      proxy: {
        '/api': 'http://127.0.0.1:8002',
      },
    },
  })
})
