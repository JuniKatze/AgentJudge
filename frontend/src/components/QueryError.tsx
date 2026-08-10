export default function QueryError({
  message,
  retry,
}: {
  message: string
  retry: () => void
}) {
  return (
    <div role="alert" className="my-4 flex items-center justify-between gap-4 rounded-lg border border-danger/25 bg-danger-light px-4 py-3 text-xs text-danger">
      <span>{message}</span>
      <button type="button" onClick={retry} className="shrink-0 font-semibold text-primary hover:underline">
        重新加载
      </button>
    </div>
  )
}
