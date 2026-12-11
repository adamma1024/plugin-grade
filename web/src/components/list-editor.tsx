import { useState } from 'react'
import { ClipboardPasteIcon, PlusIcon, XIcon } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'

/** Edit a list of short strings: one input per line, add, remove, or paste many at once. */
export function ListEditor({
  items,
  onChange,
  placeholder,
  addLabel = 'Add',
  mono,
}: {
  items: string[]
  onChange: (next: string[]) => void
  placeholder?: string
  addLabel?: string
  mono?: boolean
}) {
  const [bulk, setBulk] = useState<string | null>(null)
  const set = (i: number, v: string) => onChange(items.map((x, j) => (j === i ? v : x)))
  return (
    <div className="space-y-2">
      {items.length === 0 && bulk === null && <p className="text-sm text-muted-foreground">None yet.</p>}
      {items.map((q, i) => (
        <div key={i} className="group flex items-center gap-2">
          <span className="w-6 shrink-0 text-right text-xs text-muted-foreground tabular-nums">{i + 1}</span>
          <Input
            value={q}
            placeholder={placeholder}
            className={mono ? 'font-mono text-xs' : undefined}
            onChange={(e) => set(i, e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault()
                const next = [...items]
                next.splice(i + 1, 0, '')
                onChange(next)
                requestAnimationFrame(() => {
                  const inputs = (e.target as HTMLElement).closest('.space-y-2')?.querySelectorAll('input')
                  ;(inputs?.[i + 1] as HTMLInputElement | undefined)?.focus()
                })
              }
            }}
          />
          <Button
            variant="ghost"
            size="icon"
            aria-label="Remove"
            className="opacity-50 group-hover:opacity-100"
            onClick={() => onChange(items.filter((_, j) => j !== i))}
          >
            <XIcon />
          </Button>
        </div>
      ))}
      {bulk !== null ? (
        <div className="space-y-2">
          <Textarea
            autoFocus
            rows={6}
            value={bulk}
            placeholder="One per line"
            onChange={(e) => setBulk(e.target.value)}
          />
          <div className="flex gap-2">
            <Button
              size="sm"
              onClick={() => {
                const add = bulk.split('\n').map((s) => s.trim()).filter(Boolean)
                onChange([...items.filter((s) => s.trim()), ...add])
                setBulk(null)
              }}
            >
              Add lines
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setBulk(null)}>
              Cancel
            </Button>
          </div>
        </div>
      ) : (
        <div className="flex gap-2 pl-8">
          <Button size="sm" variant="outline" onClick={() => onChange([...items, ''])}>
            <PlusIcon /> {addLabel}
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setBulk('')}>
            <ClipboardPasteIcon /> Paste many
          </Button>
        </div>
      )}
    </div>
  )
}
