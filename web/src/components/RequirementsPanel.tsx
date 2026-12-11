import { Button } from './ui/Controls';
import { useState, type ReactNode } from 'react';
import { Check, Pencil, Plus, Trash2, X } from 'lucide-react';
import { MeasureField, OriginField, NumericField } from './QueryFields';
import { LensPicker } from './LensPicker';
import {
  MAX_CUSTOM_COLUMNS, MAX_METRIC_MINUTES, MAX_REQUIREMENTS, MAX_TARGET_INPUT,
  customMetricColumnLabel, originLabel, sanitizeMetricQuery,
  type CustomMetricColumn, type MetricQuery, type Requirement, type RequirementSummary,
} from '../utils/analyticalWorkspace';
import { getLensDescriptor } from '../utils/taxonomy';

function nextId(prefix: string, existing: readonly { id: string }[]): string {
  let n = 1;
  while (existing.some(({ id }) => id === `${prefix}${n}`)) n++;
  return `${prefix}${n}`;
}

function EditorSection({ title, description, count, summary, addLabel, canAdd, onAdd, onClose, children }: {
  title: string; description: string; count: number; summary?: RequirementSummary;
  addLabel: string; canAdd: boolean; onAdd: () => void; onClose: () => void; children: ReactNode;
}) {
  return <section className="analytics-panel" aria-label={title}>
    <header className="analytics-panel-heading">
      <div className="analytics-panel-intro">
        <strong>{title} <span className="analytics-muted">{count ? `(${count})` : ''}</span></strong>
        <p className="analytics-muted">{description}</p>
        {summary && count > 0 && <span className="analytics-coverage" aria-live="polite">
          <span>{summary.pass} match</span><span>{summary.fail} fail</span><span>{summary.unavailable} unknown</span>
        </span>}
      </div>
      <div className="analytics-section-actions">
        <Button type="button"  disabled={!canAdd} onClick={onAdd}><Plus size={13} /> {addLabel}</Button>
        <Button type="button" variant="quiet" iconOnly  aria-label="Close analysis editor" title="Close editor" onClick={onClose}><X size={15} /></Button>
      </div>
    </header>
    <div className="analytics-panel-content">{children}</div>
  </section>;
}

function EditorItem({ label, kind, id, editing, onEdit, onRemove, children }: {
  label: ReactNode; kind: 'requirement' | 'column'; id: string; editing: boolean;
  onEdit: () => void; onRemove: () => void; children: ReactNode;
}) {
  return <div className="analytics-item" data-editing={editing}>
    <div className="analytics-item-row">
      <span className="analytics-item-label">{label}</span>
      <div className="analytics-row-actions">
        <Button type="button" variant="quiet"  aria-label={`${editing ? 'Done: Edit' : 'Edit'} ${kind} ${id}`} aria-expanded={editing} onClick={onEdit}>
          {editing ? <Check size={14} /> : <Pencil size={14} />}{editing ? 'Done' : 'Edit'}
        </Button>
        <Button type="button" variant="quiet" iconOnly className="analytics-remove" aria-label={`Remove ${kind} ${id}`} onClick={onRemove}><Trash2 size={14} /></Button>
      </div>
    </div>
    {editing && <div className="analytics-editor">{children}</div>}
  </div>;
}

export interface RequirementsPanelProps {
  requirements: readonly Requirement[];
  onChange: (requirements: Requirement[]) => void;
  summary?: RequirementSummary;
  defaultLens?: string;
  onClose: () => void;
}

export function RequirementsPanel({ requirements, onChange, summary, defaultLens = 'food', onClose }: RequirementsPanelProps) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const update = (id: string, changes: Partial<Requirement>) =>
    onChange(requirements.map(r => r.id === id ? { ...r, ...changes } : r));
  const add = () => {
    const id = nextId('r', requirements);
    onChange([...requirements, { id, lens: defaultLens, origin: 'boundary', minutes: 10, minCount: 1 }]);
    setEditingId(id);
  };
  return <EditorSection title="Requirements" description="All minimums must pass. Select Matches to filter the results; missing data is unknown unless another requirement fails."
    count={requirements.length} summary={summary} addLabel="Add requirement" canAdd={requirements.length < MAX_REQUIREMENTS} onAdd={add} onClose={onClose}>
    {requirements.length === 0 && <p className="analytics-empty">No requirements yet. Add one to filter by a minimum number of reachable places.</p>}
    {requirements.map(r => <EditorItem key={r.id} id={r.id} kind="requirement" editing={editingId === r.id}
      label={<><strong title={getLensDescriptor(r.lens).fullLabel}>{getLensDescriptor(r.lens).shortLabel} ≥ {r.minCount}</strong><span className="analytics-muted">{r.minutes} min · {originLabel(r.origin)}</span></>}
      onEdit={() => setEditingId(editingId === r.id ? null : r.id)} onRemove={() => onChange(requirements.filter(item => item.id !== r.id))}>
      <LensPicker lens={r.lens} onChangeLens={lens => update(r.id, { lens })} variant="bar" />
      <div className="analytics-fields">
        <OriginField value={r.origin} onChange={origin => update(r.id, { origin })} />
        <NumericField label="Within (min)" value={r.minutes} min={0} max={MAX_METRIC_MINUTES} step={0.5} onChange={minutes => update(r.id, { minutes })} />
        <NumericField label="Minimum places" value={r.minCount} min={1} max={MAX_TARGET_INPUT} step={1} onChange={minCount => update(r.id, { minCount })} />
      </div>
    </EditorItem>)}
    {requirements.length > 1 && <Button type="button" variant="quiet" className="analytics-clear" onClick={() => { onChange([]); setEditingId(null); }}>Clear requirements</Button>}
  </EditorSection>;
}

export interface CustomColumnsPanelProps {
  columns: readonly CustomMetricColumn[];
  onChange: (columns: CustomMetricColumn[]) => void;
  defaultQuery?: MetricQuery;
  onClose: () => void;
}

const DEFAULT_QUERY: MetricQuery = { lens: 'food', origin: 'boundary', measure: 'count', minutes: 10 };

export function CustomColumnsPanel({ columns, onChange, defaultQuery = DEFAULT_QUERY, onClose }: CustomColumnsPanelProps) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const update = (id: string, query: MetricQuery) => {
    const clean = sanitizeMetricQuery(query);
    if (clean) onChange(columns.map(column => column.id === id ? { ...column, query: clean } : column));
  };
  const add = () => {
    const id = nextId('c', columns);
    onChange([...columns, { id, query: sanitizeMetricQuery(defaultQuery) ?? DEFAULT_QUERY }]);
    setEditingId(id);
  };
  return <EditorSection title="Custom columns" description="Add independent measurements to the leaderboard without changing the primary ranking."
    count={columns.length} addLabel="Add column" canAdd={columns.length < MAX_CUSTOM_COLUMNS} onAdd={add} onClose={onClose}>
    {columns.length === 0 && <p className="analytics-empty">No custom columns yet. Add a measurement to compare it alongside the primary result.</p>}
    {columns.map(({ id, query }) => <EditorItem key={id} id={id} kind="column" editing={editingId === id}
      label={<strong>{customMetricColumnLabel(query)}</strong>}
      onEdit={() => setEditingId(editingId === id ? null : id)} onRemove={() => onChange(columns.filter(column => column.id !== id))}>
      <LensPicker lens={query.lens} onChangeLens={lens => update(id, { ...query, lens })} variant="bar" />
      <div className="analytics-fields">
        <MeasureField value={query.measure} onChange={measure => {
          if (measure === 'lunch_bell') return;
          update(id, { ...query, measure, minutes: measure === 'gain' ? Math.max(1, query.minutes) : query.minutes,
            count: measure === 'time_to_count' ? query.count ?? 1 : undefined, fromMinutes: measure === 'gain' ? 0 : undefined });
        }} />
        {query.measure !== 'ratio' && <OriginField value={query.origin} onChange={origin => update(id, { ...query, origin })} />}
        {query.measure === 'gain' && <NumericField label="From (min)" value={query.fromMinutes ?? 0}
          min={0} max={Math.max(0, query.minutes - 0.5)} step={0.5} onChange={fromMinutes => update(id, { ...query, fromMinutes })} />}
        <NumericField label={query.measure === 'gain' ? 'To (min)' : 'Within (min)'} value={query.minutes}
          min={query.measure === 'gain' ? (query.fromMinutes ?? 0) + 0.5 : 0}
          max={MAX_METRIC_MINUTES} step={0.5} onChange={minutes => update(id, { ...query, minutes })} />
        {query.measure === 'time_to_count' && <NumericField label="Target places" value={query.count ?? 1}
          min={1} max={MAX_TARGET_INPUT} step={1} onChange={count => update(id, { ...query, count })} />}
      </div>
    </EditorItem>)}
    {columns.length > 1 && <Button type="button" variant="quiet" className="analytics-clear" onClick={() => { onChange([]); setEditingId(null); }}>Clear custom columns</Button>}
  </EditorSection>;
}
