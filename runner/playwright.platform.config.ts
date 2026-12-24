import { defineConfig } from '@playwright/test';
import { getPlaywrightChromiumUseOptions } from './dist/browser';

const chromiumUse = getPlaywrightChromiumUseOptions();

export default defineConfig({
  testDir: './tests',
  testMatch: ['platform-e2e.spec.ts'],
  timeout: 45_000,
  retries: 0,
  workers: 1,
  fullyParallel: false,
  outputDir: './test-results/platform-e2e',
  reporter: [['list']],
  use: {
    ...chromiumUse,
    baseURL: process.env.PLATFORM_URL || 'http://localhost:5173',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'retain-on-failure',
  },
});
