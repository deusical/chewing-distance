import { useState, type ReactNode } from 'react';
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

export function NumericField({ label, value, min, max, step, onChange }: {
  label: string; value: number; min: number; max: number; step: number; onChange: (value: number) => void;
}) {
  // A valid number applies as soon as it is typed or stepped; a partial or
  // out-of-range entry waits, and leaving the field restores the last value.
  const [draft, setDraft] = useState<string | null>(null);
  const valid = (text: string) => {
    const n = Number(text);
    return text.trim() !== '' && Number.isFinite(n) && n >= min && n <= max && Number.isInteger((n - min) / step) ? n : null;
  };
  const commit = () => setDraft(null);
  return <Field label={label}>
    <Input className="query-input" type="number" min={min} max={max} step={step}
      value={draft ?? value} onBlur={commit}
      onChange={e => {
        setDraft(e.target.value);
        const n = valid(e.target.value);
        if (n !== null && n !== value) onChange(n);
      }}
      onKeyDown={e => {
        if (e.key === 'Enter') { e.preventDefault(); e.currentTarget.blur(); }
        if (e.key === 'Escape') setDraft(null);
      }} />
  </Field>;
}
