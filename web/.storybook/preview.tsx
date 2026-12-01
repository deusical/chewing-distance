import { useEffect, type ReactNode } from 'react';
import type { Preview } from '@storybook/react-vite';
import '../src/styles/index.css';

function Theme({ theme, children }: { theme: string; children: ReactNode }) {
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    return () => { delete document.documentElement.dataset.theme; };
  }, [theme]);
  return <div className="analysis-workspace-page" style={{ height: 'auto' }}>{children}</div>;
}

const preview: Preview = {
  globalTypes: {
    theme: {
      description: 'Application theme',
      toolbar: { icon: 'circlehollow', items: ['dark', 'light'], dynamicTitle: true },
    },
  },
  initialGlobals: { theme: 'dark' },
  parameters: { layout: 'padded' },
  decorators: [(Story, context) => <Theme theme={context.globals.theme ?? 'dark'}><Story /></Theme>],
};
export default preview;
