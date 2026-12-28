// The screens in a real browser, on the computer's width and the phone's. The API is e2e/mock.mjs: invented data, no server.
import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: 'e2e', grep: /peek/,
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: 'list',
  use: { launchOptions: { args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'] },
    baseURL: 'http://localhost:4798',
    timezoneId: 'Europe/Moscow',
    reducedMotion: 'reduce',
    // the installed Chrome on a developer's machine, the bundled Chromium in CI
    channel: process.env.CI ? undefined : 'chrome',
  },
  projects: [
    { name: 'computer', use: { viewport: { width: 1440, height: 900 } } },
    { name: 'phone', use: { viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true } },
  ],
  webServer: { command: 'npx vite preview --port 4798 --strictPort', url: 'http://localhost:4798', reuseExistingServer: false },
})
