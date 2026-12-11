import { Button } from './ui/Controls';
import { useState } from 'react';
import { ChevronDown } from 'lucide-react';
import { measurementId, measurementQuery, queryLabel, type MetricQuery, type PrimaryMeasurement } from '../utils/metricEngine';
import { MeasureField, NumericField, OriginField } from './QueryFields';
import { MAX_METRIC_MINUTES, MAX_TARGET_INPUT } from '../utils/analyticalWorkspace';

interface Props {
  measurement: PrimaryMeasurement;
  lens: string;
  lunchAvailable: boolean;
  onChange: (measurement: PrimaryMeasurement) => void;
}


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
          {q.measure === 'gain' && <NumericField label="Start (min)" value={q.fromMinutes ?? 0}
            min={0} max={Math.max(0, q.minutes - 0.5)} step={0.5} onChange={fromMinutes => change({ fromMinutes })} />}
          <NumericField label={`${budgetLabel} (min)`} value={q.minutes}
            min={q.measure === 'gain' ? (q.fromMinutes ?? 0) + 0.5 : 0.5} max={MAX_METRIC_MINUTES} step={0.5}
            onChange={minutes => change({ minutes })} />
          {q.measure === 'time_to_count' && <NumericField label="Target places" value={q.count ?? 10}
            min={1} max={MAX_TARGET_INPUT} step={1} onChange={count => change({ count })} />}
          {q.measure !== 'ratio' && <OriginField value={q.origin} onChange={origin => change({ origin })} />}
        </>}
      </div>
    </div>
  );
}
