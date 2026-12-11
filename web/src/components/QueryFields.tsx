import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Field, Select, Input, LabeledSwitch } from './ui/Controls';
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
 *  leaving the field commits it. Out-of-range values snap to the nearest limit
 *  and step instead of being ignored; Escape or an empty field restores it. */
export function NumericField({ label, value, min, max, step, onChange }: {
  label: string; value: number; min: number; max: number; step: number; onChange: (value: number) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const commit = (text: string | null = draft) => {
    window.clearTimeout(timer.current);
    setDraft(null);
    if (text === null || text.trim() === '') return;
    const n = Number(text);
    if (!Number.isFinite(n)) return;
    const snapped = Math.min(max, Math.max(min, min + Math.round((n - min) / step) * step));
    const next = Number(snapped.toFixed(6));
    if (next !== value) onChange(next);
  };
  return <Field label={label}>
    <Input className="query-input" type="number" min={min} max={max} step={step} title={`${min}–${max.toLocaleString()}`}
      value={draft ?? value} onBlur={() => commit()}
      onChange={e => {
        const text = e.target.value;
        setDraft(text);
        window.clearTimeout(timer.current);
        timer.current = window.setTimeout(() => commit(text), 1000);
      }}
      onKeyDown={e => {
        if (e.key === 'Enter') { e.preventDefault(); commit(); }
        if (e.key === 'Escape') { window.clearTimeout(timer.current); setDraft(null); }
      }} />
  </Field>;
}
