import { SectionPage } from '../components/layout/SectionPage'
import { useState } from 'react'
import { useSearch } from '@tanstack/react-router'
import { ShieldCheck, BookOpen, FolderOpen, Users, Pin, ClipboardCheck } from 'lucide-react'
import { PageLayout } from '../components/layout/PageLayout'
import { VerificationQueue } from '../components/library/VerificationQueue'
import { VerifiedCatalog } from '../components/library/VerifiedCatalog'
import { CatalogEvaluationsTab } from '../components/library/CatalogEvaluations'
import { CollectionsManager } from '../components/library/CollectionsManager'
import { ExaminerManager } from '../components/library/ExaminerManager'
import { CatalogCoverageTab } from '../components/library/CatalogCoverageTab'
import { useAuth } from '../hooks/useAuth'

type Tab = 'queue' | 'catalog' | 'evaluations' | 'coverage' | 'collections' | 'examiners'

const TABS: { key: Tab; label: string; icon: typeof ShieldCheck; adminOnly?: boolean }[] = [
  { key: 'queue', label: 'Requests', icon: ShieldCheck },
  { key: 'catalog', label: 'Catalog', icon: BookOpen },
  { key: 'evaluations', label: 'Evaluations', icon: ClipboardCheck },
  { key: 'coverage', label: 'Coverage', icon: Pin },
  { key: 'collections', label: 'Collections', icon: FolderOpen },
  { key: 'examiners', label: 'Examiners', icon: Users, adminOnly: true },
]

export default function Verification() {
  const { user } = useAuth()
  const search = useSearch({ strict: false }) as { request?: string; tab?: string; evaluation?: string }
  // A notification links to the submission it is about, so open on the queue
  // with that row in view rather than making the reviewer find it.
  const [activeTab, setActiveTab] = useState<Tab>(TABS.some(t => t.key === search.tab && !t.adminOnly) ? search.tab as Tab : 'queue')

  // An admin who is not an examiner manages evaluations too (and is who a
  // filed debrief notifies where there are no examiners), so they get that
  // section; the review sections stay with examiners.
  const adminOnlyView = !user?.is_examiner && !!user?.is_admin
  if (!user?.is_examiner && !adminOnlyView) {
    return (
      <PageLayout>
        <div className="mx-auto max-w-5xl">
          <h1 className="mb-2 text-xl font-semibold text-gray-900">My sharing requests</h1>
          <p className="mb-5 text-sm text-gray-600">See the examiner’s feedback on your submissions. Open the item to make changes and submit it again from its sharing menu.</p>
          <VerificationQueue focusRequestUuid={search.request} />
        </div>
      </PageLayout>
    )
  }

  const isAdmin = !!user.is_admin
  const visibleTabs = adminOnlyView
    ? TABS.filter(t => t.key === 'queue' || t.key === 'evaluations' || t.key === 'examiners')
    : isAdmin ? TABS : TABS.filter(t => !t.adminOnly)
  const shownTab = visibleTabs.some(t => t.key === activeTab) ? activeTab : 'queue'

  return (
    <PageLayout>
      <SectionPage title="Shared items" icon={ShieldCheck} label="Shared item sections" sections={visibleTabs} active={shownTab} onSelect={setActiveTab}>
          {shownTab === 'queue' && <VerificationQueue focusRequestUuid={search.request} />}
          {shownTab === 'catalog' && <VerifiedCatalog />}
          {shownTab === 'evaluations' && <CatalogEvaluationsTab focusEvaluation={search.evaluation} />}
          {shownTab === 'coverage' && <CatalogCoverageTab />}
          {shownTab === 'collections' && <CollectionsManager />}
          {shownTab === 'examiners' && isAdmin && <ExaminerManager />}
      </SectionPage>
    </PageLayout>
  )
}
