import { useAuth } from '../hooks/useAuth'
import { WorkspaceProvider } from '../contexts/WorkspaceContext'
import { WorkspaceLayout } from '../components/workspace/WorkspaceLayout'

export function Workspace() {
  const { user } = useAuth()
  return (
    <WorkspaceProvider key={user?.id ?? 'signed-out'}>
      <WorkspaceLayout key={user?.current_team ?? 'personal'} />
    </WorkspaceProvider>
  )
}
