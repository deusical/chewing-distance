import type { Meta, StoryObj } from '@storybook/react-vite';
import { CatalogStatus, MissingPlace } from './CatalogStatus';

const meta = { title: 'Analysis/Catalog status', parameters: { layout: 'fullscreen' } } satisfies Meta;
export default meta;
type Story = StoryObj<typeof meta>;

export const Loading: Story = { render: () => <div style={{ height: '100vh' }}><CatalogStatus error={null} onRetry={() => {}} /></div> };
export const Failed: Story = { render: () => <div style={{ height: '100vh' }}><CatalogStatus error="Failed to load place index (503)" onRetry={() => {}} /></div> };
export const Missing: Story = { render: () => <div style={{ height: '100vh' }}><MissingPlace onFind={() => {}} onRankings={() => {}} /></div> };
