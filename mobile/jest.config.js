/**
 * Unit / component tests (jest-expo + @testing-library/react-native).
 * Tests live next to the code as `*.test.ts(x)`. Run with `npm test`.
 */
module.exports = {
  preset: 'jest-expo',
  setupFiles: ['<rootDir>/jest/setup.ts'],
  resolver: '<rootDir>/jest/resolver.js',
  testMatch: ['<rootDir>/src/**/*.test.ts?(x)'],
  testPathIgnorePatterns: ['/node_modules/', '/android/', '/ios/'],
  // Native build output: keep it out of the module map (slow crawl, duplicate package.json names).
  modulePathIgnorePatterns: ['<rootDir>/android/', '<rootDir>/ios/'],
  // ESM-only / untranspiled packages that have to go through Babel.
  transformIgnorePatterns: [
    '/node_modules/(?!(\\.pnpm|react-native|@react-native|@react-native-community|expo|@expo|@expo-google-fonts|react-navigation|@react-navigation|lucide-react-native|nativewind|react-native-css-interop|react-native-reanimated|react-native-worklets|react-native-gesture-handler|react-native-svg|react-native-pager-view|react-native-webview|react-native-safe-area-context|react-native-screens|@tanstack))',
    '/node_modules/react-native-reanimated/plugin/',
    '/node_modules/@react-native/babel-preset/',
  ],
  moduleNameMapper: {
    '^@/(.*)$': '<rootDir>/src/$1',
    '\\.(css)$': '<rootDir>/jest/styleMock.js',
    // The react-native export condition points at an .mjs build that Jest doesn't transform; use the CJS one.
    '^lucide-react-native$': '<rootDir>/node_modules/lucide-react-native/dist/cjs/lucide-react-native.js',
  },
  clearMocks: true,
};
