import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach } from 'vitest';

// Testing Library only cleans up by itself when Vitest's globals are on.
afterEach(cleanup);

// Browser APIs that jsdom doesn't have.
URL.createObjectURL = () => 'blob:sql-file';
URL.revokeObjectURL = () => {};

const mediaQueryList: Partial<MediaQueryList> = {
  matches: false,
  addEventListener: () => {},
  removeEventListener: () => {},
};
window.matchMedia = () => mediaQueryList as MediaQueryList;
