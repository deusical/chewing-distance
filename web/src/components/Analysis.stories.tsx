import { useRef, useState, type CSSProperties } from 'react';
import type { Meta, StoryObj } from '@storybook/react-vite';
import { CollectionPicker } from './CollectionPicker';
import { LensPicker } from './LensPicker';
import { MeasurementPicker } from './MeasurementPicker';
import { CustomColumnsPanel, RequirementsPanel } from './RequirementsPanel';
import { PaneExpandButton, WorkspaceSplitHandle } from './WorkspaceControls';
import { Button, Panel } from './ui/Controls';
import type { CollectionOption } from '../utils/collections';
import type { CollectionId } from '../types/data';
import type { PrimaryMeasurement } from '../utils/metricEngine';
import type { CustomMetricColumn, Requirement } from '../utils/analyticalWorkspace';

const meta = { title: 'Analysis/Production components' } satisfies Meta;
export default meta;
type Story = StoryObj<typeof meta>;

const collectionOptions: CollectionOption[] = [
  { id: 'universities', title: 'National Universities', count: 211, keywords: 'college school' },
  { id: 'liberal_arts', title: 'Liberal Arts Colleges', count: 50, keywords: 'college' },
  { id: 'tech_campuses', title: 'Bay Area Tech Campuses', count: 273, keywords: 'technology office' },
  { id: 'high_schools', title: 'Bay Area High Schools', count: 70, keywords: 'school' },
  { id: 'hospitals', title: 'Honor Roll Hospitals', count: 19, keywords: 'medical' },
];
function CollectionExample() {
  const [collection, setCollection] = useState<CollectionId>('universities');
  return <div style={{ display: 'flex', maxWidth: 320 }}><CollectionPicker options={collectionOptions} value={collection} onChange={setCollection} /></div>;
}
export const Collections: Story = { render: () => <CollectionExample /> };

function QueryExample({ initial }: { initial: PrimaryMeasurement }) {
  const [lens, setLens] = useState('food');
  const [measurement, setMeasurement] = useState<PrimaryMeasurement>(initial);
  return <Panel className="rankings-scope">
    <LensPicker lens={lens} onChangeLens={setLens} variant="bar" />
    <div className="rankings-query-bar"><MeasurementPicker measurement={measurement} lens={lens} lunchAvailable onChange={setMeasurement} /></div>
  </Panel>;
}
export const Reachability: Story = { render: () => <QueryExample initial="border_10m" /> };
export const TimeToTarget: Story = { render: () => <QueryExample initial="time_to_count:point:25:10" /> };

function CombinedLensExample() {
  const [lens, setLens] = useState('food.meals,food.boba,health.pharmacy,transit');
  return <Panel style={{ maxWidth: 360 }}><LensPicker lens={lens} onChangeLens={setLens} variant="bar" /></Panel>;
}
export const CombinedLens: Story = { render: () => <CombinedLensExample /> };

function RequirementsExample({ empty = false }: { empty?: boolean }) {
  const [rules, setRules] = useState<Requirement[]>(empty ? [] : [
    { id: 'r1', lens: 'food', origin: 'point', minutes: 10, minCount: 30 },
    { id: 'r2', lens: 'grocery', origin: 'boundary', minutes: 15, minCount: 5 },
  ]);
  const [open, setOpen] = useState(true);
  return <Panel>{open ? <RequirementsPanel requirements={rules} onChange={setRules} summary={{ pass: 122, fail: 151, unavailable: 0 }} onClose={() => setOpen(false)} /> : <Button onClick={() => setOpen(true)}>Open requirements</Button>}</Panel>;
}
export const Requirements: Story = { render: () => <RequirementsExample /> };
export const EmptyRequirements: Story = { render: () => <RequirementsExample empty /> };

function ColumnsExample() {
  const [columns, setColumns] = useState<CustomMetricColumn[]>([
    { id: 'c1', query: { lens: 'food', measure: 'nearest', minutes: 25, origin: 'point' } },
    { id: 'c2', query: { lens: 'food', measure: 'gain', minutes: 15, fromMinutes: 5, origin: 'boundary' } },
  ]);
  const [open, setOpen] = useState(true);
  return <Panel>{open ? <CustomColumnsPanel columns={columns} onChange={setColumns} onClose={() => setOpen(false)} /> : <Button onClick={() => setOpen(true)}>Open columns</Button>}</Panel>;
}
export const CustomColumns: Story = { render: () => <ColumnsExample /> };

function WorkspaceExample() {
  const [share, setShare] = useState(50);
  const [expanded, setExpanded] = useState<'table' | 'visual' | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  return <div className="rankings-workspace-shell" style={{ height: 320 }}>
    <div ref={ref} className="rankings-workspace" data-layout={expanded ?? 'split'}
      style={{ '--table-share': share + '%', height: '100%' } as CSSProperties}>
      {expanded !== 'visual' && <Panel className="rankings-table-panel" style={{ height: '100%' }}><div className="card-header-row"><strong>Leaderboard</strong><PaneExpandButton paneName="leaderboard" expanded={expanded === 'table'} onClick={() => setExpanded(expanded ? null : 'table')} /></div></Panel>}
      {!expanded && <WorkspaceSplitHandle container={ref} value={share} onChange={setShare} />}
      {expanded !== 'table' && <Panel className="rankings-visual-panel" style={{ height: '100%' }}><div className="card-header-row"><strong>Visualization</strong><PaneExpandButton paneName="visualization" expanded={expanded === 'visual'} onClick={() => setExpanded(expanded ? null : 'visual')} /></div></Panel>}
    </div>
  </div>;
}
export const ResizableWorkspace: Story = { render: () => <WorkspaceExample /> };


function StackedWorkspaceExample() {
  const [height, setHeight] = useState(150);
  const ref = useRef<HTMLDivElement>(null);
  const pane = useRef<HTMLDivElement>(null);
  return <div ref={ref} style={{ height: 320, display: 'flex', flexDirection: 'column', background: 'var(--surface-1)', border: '1px solid var(--border)', overflow: 'hidden' }}>
    <div ref={pane} style={{ height, flexShrink: 0, overflow: 'auto', padding: 12 }} id="example-upper-pane">Walking controls</div>
    <WorkspaceSplitHandle container={ref} orientation="horizontal" unit="pixels" value={height} resizePane={pane}
      min={64} max={240} reset={150} step={24} label="Resize controls and results" controls="example-upper-pane" onChange={setHeight} />
    <div style={{ flex: 1, minHeight: 0, overflow: 'auto', padding: 12 }}>Destination results</div>
  </div>;
}
export const ResizableStackedWorkspace: Story = { render: () => <StackedWorkspaceExample /> };
