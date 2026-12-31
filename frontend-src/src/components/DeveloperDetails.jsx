/** How well the assistant searched. The server only sends this when DEVELOPER_MODE is on. */
export default function DeveloperDetails({ metrics, chunks = [] }) {
  const percent = (value) => (value === null || value === undefined ? 'n/a' : `${Math.round(value * 100)}%`)
  return (
    <details className="mt-3 text-xs text-muted">
      <summary className="cursor-pointer">Developer details</summary>
      <p className="mt-2">
        Precision {percent(metrics.precision)} · Recall {percent(metrics.recall)} · F1 {percent(metrics.f1_score)} ·{' '}
        {metrics.relevant_chunks ?? 0} of {metrics.total_chunks ?? 0} passages relevant
      </p>
      {chunks.map((chunk, i) => (
        <p key={i} className="mt-2 border-l-2 border-line pl-2"><strong>{chunk.source}</strong> {chunk.section}<br />{chunk.text}</p>
      ))}
    </details>
  )
}
