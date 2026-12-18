const TASKS = ['List budget categories', 'Check required sections', 'Summarize the aims']

export function StepsAndTasksDiagram() {
  return (
    <svg viewBox="0 0 480 170" className="w-full" aria-label="Step 1 holds three tasks that run at the same time. Step 2 starts after all three finish and holds one task.">
      {/* Step 1: three tasks side by side in time */}
      <rect x="10" y="26" width="230" height="118" rx="8" fill="#eff6ff" stroke="#93c5fd" strokeWidth="1.5" />
      <text x="22" y="18" className="text-[11px] font-bold fill-blue-800">Step 1</text>
      {TASKS.map((label, i) => (
        <g key={label}>
          <rect x="24" y={38 + i * 34} width="202" height="26" rx="5" fill="#ffffff" stroke="#93c5fd" strokeWidth="1" />
          <text x="125" y={55 + i * 34} textAnchor="middle" className="text-[10px] fill-blue-900">{label}</text>
        </g>
      ))}
      <text x="125" y="160" textAnchor="middle" className="text-[9px] fill-gray-600">Tasks in a step run at the same time</text>

      {/* Steps run in order */}
      <line x1="246" y1="85" x2="298" y2="85" stroke="#94a3b8" strokeWidth="2" markerEnd="url(#arrow-sat)" />
      <text x="272" y="76" textAnchor="middle" className="text-[9px] fill-gray-600">then</text>

      {/* Step 2: one task that needs step 1's results */}
      <rect x="304" y="26" width="166" height="118" rx="8" fill="#f0fdf4" stroke="#86efac" strokeWidth="1.5" />
      <text x="316" y="18" className="text-[11px] font-bold fill-green-800">Step 2</text>
      <rect x="318" y="72" width="138" height="26" rx="5" fill="#ffffff" stroke="#86efac" strokeWidth="1" />
      <text x="387" y="89" textAnchor="middle" className="text-[10px] fill-green-900">Draft the review memo</text>
      <text x="387" y="160" textAnchor="middle" className="text-[9px] fill-gray-600">Steps run in order</text>

      <defs>
        <marker id="arrow-sat" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M 0 0 L 10 5 L 0 10 z" fill="#94a3b8" />
        </marker>
      </defs>
    </svg>
  )
}
