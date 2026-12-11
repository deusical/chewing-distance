import { useRef, useState } from 'react';
import type { Meta, StoryObj } from '@storybook/react-vite';
import { Download, Maximize2, Plus, Search, X } from 'lucide-react';
import { Button, Field, IconButton, Input, LabeledSwitch, Panel, SegmentedControl, Select, Toolbar } from './Controls';
import { AnchoredPopover, Modal, ModalClose } from './Overlays';

const meta = { title: 'Foundations/Controls', parameters: { layout: 'padded' } } satisfies Meta;
export default meta;
type Story = StoryObj<typeof meta>;

export const Actions: Story = {
  render: () => <Panel aria-label="Action variants" style={{ maxWidth: 640 }}>
    <Toolbar><Button><Plus size={14} /> Add requirement</Button><Button variant="quiet"><Download size={14} /> Export CSV</Button><IconButton label="Expand panel"><Maximize2 size={15} /></IconButton></Toolbar>
    <Toolbar><Button data-active="true">Selected</Button><Button variant="quiet" data-active="true">Active</Button><Button disabled>Unavailable</Button><IconButton label="Close"><X size={14} /></IconButton></Toolbar>
  </Panel>,
};

function FieldExamples() {
  const [measure, setMeasure] = useState('count');
  const [origin, setOrigin] = useState<'boundary' | 'point'>('boundary');
  return <Panel style={{ maxWidth: 640 }}><Toolbar>
    <Field label="Measure"><Select className="query-input" aria-label="Measure" value={measure} onValueChange={setMeasure}><option value="count">Reachable places</option><option value="nearest">Nearest place</option></Select></Field>
    <LabeledSwitch label="From" ariaLabel="Walk from" value={origin} onChange={setOrigin}
      options={[{ value: 'boundary', label: 'Boundary' }, { value: 'point', label: 'Main point' }]} />
    <Field label="Within (min)"><Input type="number" min={0} max={25} step={0.5} defaultValue={10} /></Field>
    <Field label="Unavailable"><Select className="query-input" aria-label="Unavailable" value="none" onValueChange={() => {}} disabled><option value="none">Not published</option></Select></Field>
  </Toolbar></Panel>;
}
export const Fields: Story = { render: () => <FieldExamples /> };

function SegmentExamples() {
  const [view, setView] = useState<'curves' | 'maps'>('curves');
  return <Toolbar>
    <SegmentedControl label="Comparison view" value={view} onChange={setView} options={[{ value: 'curves', label: 'Curves' }, { value: 'maps', label: 'Maps' }]} />
    <SegmentedControl label="Unavailable map" value="curves" onChange={() => {}} options={[{ value: 'curves', label: 'Curves' }, { value: 'maps', label: 'Maps', disabled: true }]} />
  </Toolbar>;
}
export const Segments: Story = { render: () => <SegmentExamples /> };

function OverlayExamples() {
  const [popover, setPopover] = useState(false);
  const [dialog, setDialog] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  return <Toolbar>
    <AnchoredPopover open={popover} onOpenChange={setPopover} label="Filters" matchAnchor trigger={<Button style={{ width: 210 }}>Open filters</Button>}>
      <div style={{ padding: 12 }}><Field label="Search"><Input placeholder="Find a category" /></Field></div>
    </AnchoredPopover>
    <Button onClick={() => setDialog(true)}><Search size={14} /> Open search dialog</Button>
    <Modal open={dialog} onClose={() => setDialog(false)} label="Search example" initialFocus={input}>
      <div style={{ padding: 16, display: 'grid', gap: 12, width: 320, maxWidth: '100%' }}>
        <Field label="Search"><Input ref={input} placeholder="Find a place" /></Field>
        <ModalClose render={<Button />}>Close</ModalClose>
      </div>
    </Modal>
  </Toolbar>;
}
export const Overlays: Story = { render: () => <OverlayExamples /> };
