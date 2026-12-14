import { useState } from 'react'
import { Check } from 'lucide-react'
import { downloadCertificate, selectCertificationProgram } from '../../api/certification'
import type { CertificationProgramId, CertificationProgress, ModuleDefinition } from '../../types/certification'
import { MODULES } from './modules'
import { CERTIFICATION_PROGRAM_CHANGE } from '../../lib/certificationChat'

export function programModules(progress: CertificationProgress | null): ModuleDefinition[] {
  if (!progress?.program_id) return MODULES
  return MODULES.filter(module => progress.module_ids?.includes(module.id))
    .map((module, index) => ({ ...module, number: index + 1 }))
}

export function CertificationPrograms({ progress, onSelect }: {
  progress: CertificationProgress
  onSelect: () => Promise<void>
}) {
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  if (!progress.programs) return null

  async function select(programId: CertificationProgramId) {
    setError('')
    setPending(true)
    try {
      // Under an enrollment in the original course, the choice is saved there.
      await selectCertificationProgram(programId, progress.enrollment_id ?? undefined)
      try { localStorage.setItem(CERTIFICATION_PROGRAM_CHANGE, `${programId}:${Date.now()}`) } catch { /* The current window still refreshes. */ }
      await onSelect()
    } catch {
      setError('Could not switch programs. Refresh your progress and try again.')
    } finally {
      setPending(false)
    }
  }

  return <section aria-label="Certification programs" className="@container space-y-3">
    <div className="@min-[38rem]:flex @min-[38rem]:flex-wrap @min-[38rem]:items-baseline @min-[38rem]:gap-x-4">
      <h2 className="text-xl font-bold tracking-tight text-gray-900">Certification programs</h2>
      <p className="mt-1 text-sm text-gray-600">Each program earns its own certificate.</p>
    </div>
    <div className="grid gap-2 @min-[38rem]:grid-cols-2">
      {progress.programs.map(program => {
        const selected = program.program_id === progress.program_id
        return <button key={program.program_id} type="button"
          aria-pressed={selected} aria-disabled={pending}
          onClick={() => { if (!pending && !selected) void select(program.program_id) }}
          className="group grid w-full grid-cols-[1fr_auto] content-start items-center gap-x-3 gap-y-1 rounded-lg border border-gray-300 bg-white px-3.5 py-3 text-left hover:border-gray-500 aria-pressed:border-highlight-on-light aria-pressed:bg-highlight/8">
          <strong className="text-base leading-tight text-gray-900">{program.course_title}</strong>
          <span aria-hidden="true" className="flex size-5 items-center justify-center rounded-full border border-gray-400 group-aria-pressed:border-highlight-on-light group-aria-pressed:bg-highlight-on-light">
            {selected && <Check size={13} strokeWidth={3} className="text-white" />}
          </span>
          <span className="col-span-2 text-sm leading-snug text-gray-700">{program.description}</span>
          <span className="col-span-2 mt-1 text-xs font-medium text-gray-600">{program.certified ? 'Certified' : `${program.modules_completed} of ${program.module_ids.length} ${program.module_ids.length === 1 ? 'module' : 'modules'} complete`}</span>
        </button>
      })}
    </div>
    {progress.legacy_certificate_available && <button type="button" className="text-xs underline"
      onClick={() => void downloadCertificate().catch(() => setError('Could not download your original certificate. Try again.'))}>
      Download original Vandal Workflow Architect certificate
    </button>}
    {error && <p role="alert" className="text-xs text-red-700">{error}</p>}
  </section>
}
