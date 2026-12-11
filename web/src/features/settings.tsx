import { useId, useState } from 'react'
import { PlusIcon } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import type { Bench, ModelInfo } from '@/lib/types'
import { PASS_DEFAULTS, Section, type SetBench } from './shared'

// The efforts bench.toml accepts (bench.py EFFORTS); Codex's model list can name more.
const EFFORTS = ['minimal', 'low', 'medium', 'high', 'xhigh']

const PASS_LABELS: Record<keyof typeof PASS_DEFAULTS, string> = {
  selection: 'Discovery: opens it at least (%)',
  false_trigger: 'False triggers at most (%)',
  rec_share: 'Recommendation share at least (%)',
  score: 'Benchmark score at least (0–100)',
  lift: 'Lift over no plugin at least (points)',
  pass_k: 'Cases passing every try at least (%)',
}

export function Settings({ bench, setBench, models }: { bench: Bench; setBench: SetBench; models: ModelInfo[] }) {
  const num = (k: 'trials' | 'parallel' | 'timeout_sec', v: string) => setBench((b) => ({ ...b, [k]: v === '' ? undefined : Number(v) }))
  return (
    <div className="space-y-6">
      <Section title="Models to grade on" description="Every area runs once per model. The effort is the reasoning level Codex uses.">
        <ModelPicker value={bench.models} available={models} onChange={(m) => setBench((b) => ({ ...b, models: m }))} />
      </Section>
      <Section title="Judge models" description="Score rubric lines. Use a model different from the ones graded; two judges show how much they agree.">
        <ModelPicker value={bench.judges ?? []} available={models} onChange={(m) => setBench((b) => ({ ...b, judges: m.length ? m : undefined }))} />
      </Section>
      <Section title="Run size">
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="Tries per question or case" hint="More tries, tighter intervals.">
            <Input type="number" min={1} max={20} value={bench.trials ?? 2} onChange={(e) => num('trials', e.target.value)} />
          </Field>
          <Field label="Sessions at once" hint="Codex sessions running in parallel.">
            <Input type="number" min={1} max={32} value={bench.parallel ?? 4} onChange={(e) => num('parallel', e.target.value)} />
          </Field>
          <Field label="Default time limit (s)" hint="Per session; cases can override.">
            <Input type="number" min={30} max={7200} value={bench.timeout_sec ?? 600} onChange={(e) => num('timeout_sec', e.target.value)} />
          </Field>
        </div>
      </Section>
      <Section title="Benchmark score" description="How checks and rubric combine into the 0–100 score.">
        <div className="grid gap-4 sm:grid-cols-2">
          {(['checks', 'rubric'] as const).map((k) => (
            <Field key={k} label={`Weight of ${k}`}>
              <Input
                type="number"
                min={0}
                step={0.5}
                value={bench.score?.[k] ?? 1}
                onChange={(e) => setBench((b) => ({ ...b, score: { ...b.score, [k]: Number(e.target.value) } }))}
              />
            </Field>
          ))}
        </div>
      </Section>
      <Section title="Pass lines" description="Numbers below these are marked red in results.">
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {(Object.keys(PASS_DEFAULTS) as (keyof typeof PASS_DEFAULTS)[]).map((k) => (
            <Field key={k} label={PASS_LABELS[k]}>
              <Input
                type="number"
                value={bench.pass?.[k] ?? PASS_DEFAULTS[k]}
                onChange={(e) =>
                  setBench((b) => {
                    const pass = { ...b.pass }
                    const v = Number(e.target.value)
                    if (e.target.value === '' || v === PASS_DEFAULTS[k]) delete pass[k]
                    else pass[k] = v
                    return { ...b, pass: Object.keys(pass).length ? pass : undefined }
                  })
                }
              />
            </Field>
          ))}
        </div>
      </Section>
    </div>
  )
}

// The wrapping <label> ties the text to its input for screen readers and clicks.
function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <label className="block space-y-1.5">
      <span className="text-sm leading-none font-medium">{label}</span>
      {children}
      {hint && <span className="block text-xs text-muted-foreground">{hint}</span>}
    </label>
  )
}

/** Pick models from the ones this Codex login offers, each with an effort; or type any other. */
function ModelPicker({ value, available, onChange }: { value: string[]; available: ModelInfo[]; onChange: (v: string[]) => void }) {
  const [custom, setCustom] = useState('')
  const uid = useId() // the model and judge pickers list the same models; ids must differ
  const parse = (raw: string) => {
    const i = raw.lastIndexOf(':')
    return i > 0 ? { slug: raw.slice(0, i), effort: raw.slice(i + 1) } : { slug: raw, effort: '' }
  }
  const chosen = value.map(parse)
  const known = new Set(available.map((m) => m.slug))
  const extra = chosen.filter((c) => !known.has(c.slug))
  const setEffort = (slug: string, effort: string) =>
    onChange(value.map((raw) => (parse(raw).slug === slug ? (effort && effort !== 'default' ? `${slug}:${effort}` : slug) : raw)))
  return (
    <div className="space-y-2">
      {available.length === 0 && <p className="text-sm text-muted-foreground">Codex's model list isn't available; type model names below.</p>}
      {available.map((m) => {
        const on = chosen.find((c) => c.slug === m.slug)
        const efforts = m.efforts.filter((e) => EFFORTS.includes(e))
        return (
          <div key={m.slug} className="flex items-center gap-3">
            <Checkbox
              id={`${uid}-${m.slug}`}
              checked={!!on}
              onCheckedChange={(v) => onChange(v ? [...value, m.efforts.includes('low') ? `${m.slug}:low` : m.slug] : value.filter((raw) => parse(raw).slug !== m.slug))}
            />
            <Label htmlFor={`${uid}-${m.slug}`} className="w-56 font-normal">
              {m.name} <span className="font-mono text-xs text-muted-foreground">{m.slug}</span>
            </Label>
            {on && efforts.length > 0 && (
              <Select value={on.effort || 'default'} onValueChange={(e) => setEffort(m.slug, e)}>
                <SelectTrigger size="sm" className="w-32" aria-label={`Effort for ${m.name}`}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="default">default effort</SelectItem>
                  {efforts.map((e) => (
                    <SelectItem key={e} value={e}>{e}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
          </div>
        )
      })}
      {extra.map((c) => {
        const raw = c.effort ? `${c.slug}:${c.effort}` : c.slug
        return (
          <div key={raw} className="flex items-center gap-3">
            <Checkbox checked aria-label={`Remove ${raw}`} onCheckedChange={() => onChange(value.filter((v) => v !== raw))} />
            <span className="font-mono text-sm">{raw}</span>
          </div>
        )
      })}
      <form
        className="flex gap-2 pt-2"
        onSubmit={(e) => {
          e.preventDefault()
          const v = custom.trim()
          if (v && !value.includes(v)) onChange([...value, v])
          setCustom('')
        }}
      >
        <Input className="max-w-xs font-mono text-xs" placeholder="other model, e.g. name@provider:low" value={custom} onChange={(e) => setCustom(e.target.value)} />
        <Button type="submit" size="sm" variant="outline" disabled={!custom.trim()}>
          <PlusIcon /> Add
        </Button>
      </form>
    </div>
  )
}
