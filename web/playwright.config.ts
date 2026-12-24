import { defineConfig } from '@playwright/test';

// Runs against the containers: docker compose up -d --build --wait api worker
export default defineConfig({
  testDir: 'e2e',
  timeout: 60_000,
  use: { baseURL: 'http://localhost:8000', viewport: { width: 1200, height: 760 } },
});
