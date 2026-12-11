import { CheckCircle2, Sparkles } from 'lucide-react'
import { cn } from '../../lib/cn'
import type { ModuleDefinition, CertificationProgress, TierDefinition } from '../../types/certification'
import { TIERS } from './constants'
import { ModuleCard } from './ModuleCard'
import { hasOutcomeAssessment } from '../../lib/certificationAssessment'
import { moduleMaxXp } from './moduleXp'

export function JourneyMap({
  modules,
  tiers = TIERS,
  progress,
  activeModule,
  isModuleLocked,
  onModuleClick,
  prerequisites,
  starBonusXp,
  maximumStars,
}: {
  modules: ModuleDefinition[]
  tiers?: TierDefinition[]
  progress: CertificationProgress | null
  activeModule: string | null
  isModuleLocked: (moduleId: string) => boolean
  onModuleClick: (moduleId: string) => void
  prerequisites?: Record<string, string[]>
  /** Per-star XP and the star scale; a module's card shows its full XP range. */
  starBonusXp?: number
  maximumStars?: number
}) {
  const groups = progress?.program_id ? [{ name: progress.program_id, moduleIds: modules.map(module => module.id), theme: '', narrative: '' }] : tiers
  return (
    <div className="space-y-6">
      {/* Duration claims require learner evidence; explain resume instead. */}
      <p className="text-xs leading-relaxed text-gray-600">
        {modules.length === 1 ? '1 module' : `${modules.length} modules`}. Work at your own pace.
        {progress?.enrollment_id ? ' Use Save this place in a lesson to resume on any device.' : ' Your reading place is saved in this browser.'}
      </p>
      {groups.map((tier, tierIdx) => {
        const tierModules = tier.moduleIds
          .map(id => modules.find(m => m.id === id)!)
          .filter(Boolean)
        if (!tierModules.length) return null
        const completedInTier = tierModules.filter(
          m => progress?.modules[m.id]?.completed
        ).length
        const tierComplete = completedInTier === tierModules.length && tierModules.length > 0
        const pct = tierModules.length > 0 ? Math.round((completedInTier / tierModules.length) * 100) : 0

        return (
          <div key={tier.name}>
            {/* Tier header */}
            {!progress?.program_id && <div
              className={cn(
                'flex items-center gap-3 p-4 mb-3 border-2',
                tierComplete ? 'border-green-200 bg-green-50/50' : 'border-gray-200 bg-white',
              )}
              style={{ borderRadius: 'var(--ui-radius, 12px)' }}
            >
              <div className={cn(
                'w-10 h-10 flex items-center justify-center shrink-0',
                tierComplete ? 'bg-green-100' : 'bg-gray-100',
              )} style={{ borderRadius: 'var(--ui-radius, 12px)' }}>
                {tierComplete ? (
                  <CheckCircle2 size={22} aria-hidden="true" className="text-green-700" />
                ) : tierIdx === 0 ? (
                  <Sparkles size={22} aria-hidden="true" className="text-blue-500" />
                ) : tierIdx === 1 ? (
                  <Sparkles size={22} aria-hidden="true" className="text-purple-500" />
                ) : (
                  <Sparkles size={22} aria-hidden="true" className="text-amber-500" />
                )}
              </div>
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-2">
                  <h3 className={cn(
                    'text-sm font-bold',
                    tierComplete ? 'text-green-800' : 'text-gray-900',
                  )}>
                    {tier.name}
                  </h3>
                  <span className="text-xs text-gray-500">&middot;</span>
                  <span className="text-xs font-medium text-gray-500">{tier.theme}</span>
                </div>
                <p className="text-xs text-gray-500 mt-0.5 italic">{tier.narrative}</p>
              </div>
              <div className="shrink-0 text-right" role="progressbar" aria-label={`${tier.name} modules completed`} aria-valuemin={0} aria-valuemax={tierModules.length} aria-valuenow={completedInTier} aria-valuetext={`${completedInTier} of ${tierModules.length} modules complete`}>
                <span className={cn(
                  'text-sm font-bold',
                  tierComplete ? 'text-green-700' : pct > 0 ? 'text-highlight' : 'text-gray-500',
                )} style={pct > 0 && !tierComplete ? { color: 'var(--highlight-on-light, #806600)' } : undefined}>
                  {pct}%
                </span>
                <div className="text-[10px] text-gray-500">
                  {completedInTier}/{tierModules.length}
                </div>
              </div>
            </div>}

            {/* Module cards with connecting line */}
            <div className="relative pl-6">
              {/* Vertical connecting line */}
              <div className="space-y-5">
                {tierModules.map((module) => {
                  const modProgress = progress?.modules[module.id]
                  const locked = isModuleLocked(module.id)
                  const completed = modProgress?.completed || false
                  const prevModule = module.number > 0 ? modules.find(m => m.number === module.number - 1) : null
                  const required = prerequisites?.[module.id]
                  const remaining = required?.filter(id => !progress?.modules[id]?.completed)
                  const lockedReason = prerequisites ? remaining?.length
                    ? `Complete ${remaining.map(id => modules.find(item => item.id === id)?.title || id).join(', ')} to unlock.`
                    : 'The requirements for this module could not be confirmed. Refresh your course.'
                    : progress?.enrollment_id ? 'The requirements for this module could not be confirmed. Refresh your course.' : undefined

                  return (
                    <div key={module.id} className="relative flex items-start gap-3">
                      {module !== tierModules[tierModules.length - 1] && <div aria-hidden="true" className="absolute -left-[19px] top-6 -bottom-11 w-0.5 bg-gray-200" />}
                      {/* Node dot on the line */}
                      <div
                        className={cn(
                          'absolute -left-6 top-5 w-3 h-3 rounded-full border-2 z-10',
                          completed ? 'bg-green-500 border-green-500' : locked ? 'bg-gray-200 border-gray-300' : 'bg-white border-highlight',
                        )}
                        style={!completed && !locked ? { borderColor: 'var(--highlight-on-light, #806600)' } : undefined}
                      />

                      <div className="min-w-0 flex-1">
                        <ModuleCard
                          module={module}
                          completed={completed}
                          stars={modProgress?.stars || 0}
                          locked={locked}
                          active={activeModule === module.id}
                          onClick={() => onModuleClick(module.id)}
                          previousModuleTitle={prevModule?.title}
                          lockedReason={lockedReason}
                          starBonusXp={starBonusXp}
                          maxXp={starBonusXp && maximumStars && !hasOutcomeAssessment(module)
                            ? moduleMaxXp(module.xp, starBonusXp, maximumStars) : undefined}
                        />
                      </div>
                    </div>
                  )
                })}
              </div>
            </div>
          </div>
        )
      })}
    </div>
  )
}
