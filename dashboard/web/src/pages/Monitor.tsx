import { useState } from 'react'
import { EventStream } from './EventStream'
import { Timeline } from './Timeline'

const SUB_TABS = [
  { key: 'stream', label: '实时流' },
  { key: 'timeline', label: '时间轴' },
] as const

type SubKey = (typeof SUB_TABS)[number]['key']

export function Monitor() {
  const [tab, setTab] = useState<SubKey>('stream')
  return (
    <div data-testid="page-monitor">
      <div className="mb-4 flex gap-5 border-b border-line">
        {SUB_TABS.map((t) => (
          <button
            key={t.key}
            onClick={() => setTab(t.key)}
            className={`relative py-2 text-[13px] font-medium tracking-wide transition-colors ${
              tab === t.key ? 'text-ink' : 'text-mid hover:text-ink'
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>
      {tab === 'stream' && <EventStream />}
      {tab === 'timeline' && <Timeline />}
    </div>
  )
}
