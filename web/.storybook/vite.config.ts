import { defineConfig } from 'vite';

// No live-data proxy, publication plugins, or copied site bundles in Storybook.
export default defineConfig({ publicDir: false });
