import { Button } from './ui/Controls';
import { useState } from 'react';
import { ChevronDown } from 'lucide-react';
import { measurementId, measurementQuery, queryLabel, type MetricQuery, type PrimaryMeasurement } from '../utils/metricEngine';
import { MeasureField, OriginField, QuerySelect } from './QueryFields';

interface Props {
  measurement: PrimaryMeasurement;
  lens: string;
  lunchAvailable: boolean;
  onChange: (measurement: PrimaryMeasurement) => void;
}

const minutes = Array.from({ length: 25 }, (_, i) => i + 1);

export function MeasurementPicker({ measurement, lens, lunchAvailable, onChange }: Props) {
  const q = measurementQuery(lens, measurement);
  const change = (patch: Partial<MetricQuery>) => onChange(measurementId({ ...q, ...patch }));
  const time = q.measure === 'nearest' || q.measure === 'time_to_count';
  const budgetLabel = time ? 'Limit' : q.measure === 'gain' ? 'End' : 'Within';
  const [expanded, setExpanded] = useState(false);
  const summary = measurement === 'lunch_bell' ? 'Lunch Bell' : q.measure === 'count' ? 'Reachable places · ' + queryLabel(q) : queryLabel(q);
  return (
    <div className="metric-measurement-picker" data-expanded={expanded} role="group" aria-label="Primary measurement">
      <Button type="button" variant="quiet" className="query-summary-toggle" aria-expanded={expanded} aria-controls="primary-query-fields" onClick={() => setExpanded(v => !v)}>
        <span>Measure <strong>{summary}</strong></span><ChevronDown size={14} />
      </Button>
      <div className="primary-query-fields" id="primary-query-fields">
        <MeasureField label="Measure" value={measurement === 'lunch_bell' ? 'lunch_bell' : q.measure} lunchAvailable={lunchAvailable}
          onChange={measure => {
            if (measure === 'lunch_bell') { onChange('lunch_bell'); return; }
            change({ measure, minutes: measure === 'nearest' || measure === 'time_to_count' ? 25 : Math.max(1, Math.round(q.minutes)),
              count: 10, fromMinutes: Math.max(0, Math.min(5, Math.round(q.minutes) - 1)) });
          }} />
        {measurement !== 'lunch_bell' && <>
          {q.measure === 'gain' && <QuerySelect label="Start" ariaLabel="Start minute" value={q.fromMinutes ?? 0}
            onChange={v => change({ fromMinutes: Number(v) })}>
            {Array.from({ length: q.minutes }, (_, i) => <option key={i} value={i}>{i} min</option>)}
          </QuerySelect>}
          <QuerySelect label={budgetLabel} ariaLabel={`${budgetLabel} minutes`} value={q.minutes}
            onChange={v => change({ minutes: Number(v), fromMinutes: Math.min(q.fromMinutes ?? 0, Number(v) - 1) })}>
            {minutes.map(m => <option key={m} value={m}>{m} min</option>)}
          </QuerySelect>
          {q.measure === 'time_to_count' && <QuerySelect label="Target" ariaLabel="Target places" value={q.count ?? 10}
            onChange={v => change({ count: Number(v) })}>
            {[...new Set([1,2,3,5,10,15,20,25,50,100,250,500,q.count ?? 10])].sort((a,b)=>a-b)
              .map(n => <option key={n} value={n}>{n} places</option>)}
          </QuerySelect>}
          {q.measure !== 'ratio' && <OriginField value={q.origin} onChange={origin => change({ origin })} />}
        </>}
      </div>
    </div>
  );
}
