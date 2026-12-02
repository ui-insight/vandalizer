import { useState } from 'react'
import { Award, Download, Loader2 } from 'lucide-react'
import type { CertificationProgress } from '../../types/certification'
import { downloadCertificate } from '../../api/certification'

export function CertifiedBanner({ progress }: { progress: CertificationProgress }) {
  const [downloading, setDownloading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const handleDownload = async () => {
    setDownloading(true)
    setError(null)
    try {
      await downloadCertificate(progress.enrollment_id, progress.program_id)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Download failed')
    } finally {
      setDownloading(false)
    }
  }

  return (
    <div
      data-cert-certificate
      className="relative overflow-hidden px-4 py-5 text-center sm:p-6"
      style={{
        borderRadius: 'var(--ui-radius, 12px)',
        background: 'linear-gradient(135deg, #191919, #2d2d2d)',
      }}
    >
      <p className="flex items-center justify-center gap-2 text-xs font-semibold text-gray-200">
        <Award size={18} aria-hidden="true" className="text-highlight-on-dark" />University of Idaho &middot; Certified
      </p>
      <h2 className="mt-1 text-2xl font-bold text-white">
        {progress.course_title || 'Vandal Workflow Architect'}
      </h2>
      <p className="text-gray-300 text-sm mt-2">
        {progress.module_ids ? progress.module_ids.filter(id => progress.modules[id]?.completed).length : Object.values(progress.modules).filter(module => module.completed).length} modules completed &middot; {progress.total_xp.toLocaleString()} XP &middot; <span className="capitalize">{progress.level}</span> level
      </p>
      {progress.course_version && <p className="text-gray-300 text-xs mt-1">Course version: {progress.course_version}</p>}
      <button
        type="button"
        onClick={handleDownload}
        disabled={downloading}
        title="A one-page PDF with your name, certification date and level, ready to print"
        className="mt-4 inline-flex min-h-11 items-center gap-2 px-4 py-3 bg-highlight text-highlight-text text-sm font-bold hover:brightness-90 transition-all disabled:opacity-60"
        style={{ borderRadius: 'var(--ui-radius, 12px)' }}
      >
        {downloading ? <Loader2 size={16} className="animate-spin" /> : <Download size={16} />}
        Download certificate (PDF)
      </button>
      {error && <p className="text-red-400 text-xs mt-2" role="alert">{error}</p>}
    </div>
  )
}
