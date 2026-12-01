import { spawnSync } from 'node:child_process';
import { resolve } from 'node:path';

const update = process.argv.includes('--update');
const capture = process.argv.includes('--capture');
const result = spawnSync(process.execPath, [
  resolve('node_modules/@playwright/test/cli.js'), 'test', 'visual.spec.ts',
  '--output=test-results/visual-baseline', '--reporter=list',
  '--update-snapshots=' + (update ? 'all' : 'none'),
], { stdio: 'inherit', env: { ...process.env, CD_VISUAL: '1', CD_VISUAL_BASELINES: capture ? '0' : '1' } });
process.exit(result.status ?? 1);
