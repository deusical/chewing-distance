import { useState, type ReactNode } from 'react';
import { Field, Select, Input } from './ui/Controls';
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
    <Select className="query-input" aria-label={ariaLabel} value={value} onChange={e => onChange(e.target.value)}>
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
  return <QuerySelect label="From" ariaLabel={ariaLabel} value={value} onChange={v => onChange(v as MetricOrigin)}>
    <option value="boundary">Boundary</option>
    <option value="point">Main point</option>
  </QuerySelect>;
}

export function NumericField({ label, value, min, max, step, onChange }: {
  label: string; value: number; min: number; max: number; step: number; onChange: (value: number) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const commit = () => {
    if (draft !== null && draft.trim()) {
      const n = Number(draft);
      if (Number.isFinite(n) && n >= min && n <= max && Number.isInteger((n - min) / step)) onChange(n);
    }
    setDraft(null);
  };
  return <Field label={label}>
    <Input className="query-input" type="number" min={min} max={max} step={step}
      value={draft ?? value} onChange={e => setDraft(e.target.value)} onBlur={commit}
      onKeyDown={e => {
        if (e.key === 'Enter') { e.preventDefault(); e.currentTarget.blur(); }
        if (e.key === 'Escape') setDraft(null);
      }} />
  </Field>;
}
