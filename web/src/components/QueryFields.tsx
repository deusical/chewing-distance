import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Field, Select, Input, LabeledSwitch } from './ui/Controls';
import { Minus, Plus } from 'lucide-react';
import type { MetricMeasure, MetricOrigin } from '../utils/metricEngine';

export const measureOptions: readonly { value: MetricMeasure; label: string }[] = [
  { value: 'count', label: 'Reachable places' },
  { value: 'nearest', label: 'Nearest place' },
  { value: 'time_to_count', label: 'Time to target' },
  { value: 'gain', label: 'Additional places' },
  { value: 'ratio', label: 'Boundary / point ratio' },
];

export function QuerySelect({ label, ariaLabel, value, onChange, children }: {
  label: string; ariaLabel?: string; value: string | number;
  onChange: (value: string) => void; children: ReactNode;
}) {
  return <Field label={label}>
    <Select className="query-input" aria-label={ariaLabel} value={value} onValueChange={onChange}>
      {children}
    </Select>
  </Field>;
}

export function MeasureField({ label = 'Measure', value, onChange, lunchAvailable = false }: {
  label?: string; value: MetricMeasure | 'lunch_bell'; onChange: (value: MetricMeasure | 'lunch_bell') => void; lunchAvailable?: boolean;
}) {
  return <QuerySelect label={label} ariaLabel="Measure" value={value} onChange={v => onChange(v as MetricMeasure | 'lunch_bell')}>
    {measureOptions.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
    {lunchAvailable && <option value="lunch_bell">Lunch Bell</option>}
  </QuerySelect>;
}

export function OriginField({ value, onChange, ariaLabel }: {
  value: MetricOrigin; onChange: (origin: MetricOrigin) => void; ariaLabel?: string;
}) {
  return <LabeledSwitch label="From" ariaLabel={ariaLabel ?? 'Walk from'} value={value} onChange={onChange}
    options={[{ value: 'boundary', label: 'Boundary' }, { value: 'point', label: 'Main point' }]} />;
}

/** Typed number that settles before it applies: a pause of a second, Enter or
 *  leaving the field commits it, and the − / + steps wait the same way so a
 *  run of clicks recomputes once. Out-of-range values snap to the nearest limit
 *  and step instead of being ignored; Escape or an empty field restores it. */
export function NumericField({ label, value, min, max, step, onChange }: {
  label: string; value: number; min: number; max: number; step: number; onChange: (value: number) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const timer = useRef<number | undefined>(undefined);
  // The timer fires after later renders, so it reads the latest props and draft,
  // not the ones from when it was scheduled.
  const latest = useRef({ value, min, max, step, onChange, draft });
  latest.current = { value, min, max, step, onChange, draft: latest.current.draft };
  const snap = (n: number) => {
    const { min: lo, max: hi, step: by } = latest.current;
    return Number(Math.min(hi, Math.max(lo, lo + Math.round((n - lo) / by) * by)).toFixed(6));
  };
  const apply = (text: string | null) => {
    if (text === null || text.trim() === '') return;
    const n = Number(text);
    if (!Number.isFinite(n)) return;
    const next = snap(n);
    if (next !== latest.current.value) latest.current.onChange(next);
  };
  const setPending = (text: string | null) => { latest.current.draft = text; setDraft(text); };
  const commit = () => {
    window.clearTimeout(timer.current);
    const text = latest.current.draft;
    setPending(null);
    apply(text);
  };
  const schedule = (text: string) => {
    setPending(text);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(commit, 1000);
  };
  // Leaving the view mid-edit still applies what was typed.
  useEffect(() => () => {
    window.clearTimeout(timer.current);
    apply(latest.current.draft);
  }, []);
  const stepBy = (direction: 1 | -1) => {
    const pending = latest.current.draft;
    const base = pending !== null && pending.trim() !== '' && Number.isFinite(Number(pending)) ? Number(pending) : latest.current.value;
    schedule(String(snap(base + direction * step)));
  };
  const current = draft !== null && draft.trim() !== '' && Number.isFinite(Number(draft)) ? Number(draft) : value;
  // The − / + sit beside the label, not in it, so they stay out of the input's name.
  return <span className="query-number-field">
    <Field label={label}>
      <Input className="query-input" type="number" aria-label={label} min={min} max={max} step={step} title={`${min}–${max.toLocaleString()}`}
        value={draft ?? value} onBlur={commit}
        onChange={e => schedule(e.target.value)}
        onKeyDown={e => {
          if (e.key === 'Enter') { e.preventDefault(); commit(); }
          if (e.key === 'Escape') { window.clearTimeout(timer.current); setPending(null); }
          if (e.key === 'ArrowUp' || e.key === 'ArrowDown') { e.preventDefault(); stepBy(e.key === 'ArrowUp' ? 1 : -1); }
        }} />
    </Field>
    <span className="query-steppers">
      <button type="button" tabIndex={-1} aria-label={`Decrease ${label}`} disabled={current <= min}
        onMouseDown={e => e.preventDefault()} onClick={() => stepBy(-1)}><Minus size={12} aria-hidden="true" /></button>
      <button type="button" tabIndex={-1} aria-label={`Increase ${label}`} disabled={current >= max}
        onMouseDown={e => e.preventDefault()} onClick={() => stepBy(1)}><Plus size={12} aria-hidden="true" /></button>
    </span>
  </span>;
}
