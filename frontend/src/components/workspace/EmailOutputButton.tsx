import { useMemo, useState } from 'react'
import { Mail } from 'lucide-react'
import { openEmailDraft } from '../../lib/emailChatReply'
import { emailDraftFromOutput } from '../../lib/emailWorkflowOutput'

/** Opens a workflow's text output as a draft in the person's own email app
 * (issue #1286: a Form Filler's filled email could only leave by copy and
 * paste). Vandalizer sends nothing: the person picks the recipients, reads
 * the draft and sends it from their own account. Not shown when there is no
 * text to put in the draft. */
export function EmailOutputButton({ text, subject = '', variant = 'button' }: {
  text: string
  /** Used when the output has no "Subject:" line of its own. */
  subject?: string
  /** `button` sits beside Download and Save to folder; `icon` beside a copy icon. */
  variant?: 'button' | 'icon'
}) {
  const draft = useMemo(() => emailDraftFromOutput(text), [text])
  // A note is about the output it was raised for: a new result clears it.
  const [raised, setNote] = useState<{ about: string; text: string; failed: boolean } | null>(null)
  const note = raised?.about === text ? raised : null
  if (!draft.body) return null
  const email = async (event: React.MouseEvent) => {
    event.stopPropagation()
    setNote(null)
    const sent = await openEmailDraft({ subject: draft.subject || subject.slice(0, 200), body: draft.body })
    if (sent === 'copied') setNote({ about: text, failed: false, text: 'This output is too long to pass to your email app, so it was copied. Paste it into the email.' })
    if (sent === 'failed') setNote({ about: text, failed: true, text: 'This output is too long to pass to your email app. Copy it, then paste it into an email.' })
  }
  const title = 'Open this output as a draft in your email app. Nothing is sent from Vandalizer.'
  return <>
    {variant === 'icon' ? (
      <button type="button" onClick={email} title={title} aria-label="Email workflow output"
        style={{ display: 'inline-flex', alignItems: 'center', justifyContent: 'center', width: 36, height: 36, borderRadius: 'var(--workspace-radius-small)', border: 'none', background: 'transparent', cursor: 'pointer', color: '#4b5563', flexShrink: 0 }}>
        <Mail size={14} />
      </button>
    ) : (
      <button type="button" onClick={email} title={title} aria-label="Email workflow output"
        style={{
          display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', padding: 'var(--workspace-space-8) var(--workspace-space-16)',
          fontSize: 'var(--workspace-font-control)', fontWeight: 600, fontFamily: 'inherit',
          border: '1px solid var(--workspace-border)', borderRadius: 'var(--workspace-radius-small)',
          backgroundColor: '#fff', cursor: 'pointer', color: '#374151',
        }}>
        <Mail style={{ width: 14, height: 14 }} />
        Email
      </button>
    )}
    {note && <p role={note.failed ? 'alert' : 'status'} style={{ flexBasis: '100%', margin: 0, fontSize: 'var(--workspace-font-meta)', color: note.failed ? '#b91c1c' : '#526071' }}>{note.text}</p>}
  </>
}
