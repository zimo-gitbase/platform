import { defineConfig } from '@playwright/test';
import { getPlaywrightChromiumUseOptions } from './dist/browser';

const chromiumUse = getPlaywrightChromiumUseOptions();

export default defineConfig({
  testDir: './tests',
  testMatch: ['invariants.spec.ts'],
  timeout: 30_000,
  retries: 0,
  workers: 1,
  fullyParallel: false,
  outputDir: './test-results/browser-invariants',
  reporter: [['list'], ['json', { outputFile: './test-results/browser-invariants/results.json' }]],
  use: {
    ...chromiumUse,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'retain-on-failure',
  },
});
