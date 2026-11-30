/* Global mocks for native modules that have no JS implementation under Jest. */

jest.mock('react-native-worklets', () => require('react-native-worklets/src/mock'));
jest.mock('react-native-reanimated', () => require('react-native-reanimated/mock'));

require('react-native-gesture-handler/jestSetup');

// In-memory secure store, shared by everything in one test file.
jest.mock('expo-secure-store', () => {
  const store = new Map<string, string>();
  return {
    getItemAsync: jest.fn(async (key: string) => store.get(key) ?? null),
    setItemAsync: jest.fn(async (key: string, value: string) => {
      store.set(key, value);
    }),
    deleteItemAsync: jest.fn(async (key: string) => {
      store.delete(key);
    }),
    __store: store,
  };
});

jest.mock('expo-localization', () => ({
  getLocales: jest.fn(() => [{ languageCode: 'en', languageTag: 'en-US' }]),
  getCalendars: jest.fn(() => [{ timeZone: 'Asia/Tashkent' }]),
}));

jest.mock('expo-router', () => {
  const router = {
    push: jest.fn(),
    replace: jest.fn(),
    back: jest.fn(),
    navigate: jest.fn(),
    canGoBack: jest.fn(() => true),
    setParams: jest.fn(),
  };
  return {
    router,
    useRouter: () => router,
    useLocalSearchParams: jest.fn(() => ({})),
    useGlobalSearchParams: jest.fn(() => ({})),
    useSegments: jest.fn(() => []),
    usePathname: jest.fn(() => '/'),
    useFocusEffect: jest.fn(),
    Link: ({ children }: { children: unknown }) => children,
    Redirect: () => null,
    Stack: Object.assign(() => null, { Screen: () => null }),
    Tabs: Object.assign(() => null, { Screen: () => null }),
  };
});

jest.mock('expo-web-browser', () => ({
  openAuthSessionAsync: jest.fn(async () => ({ type: 'dismiss' })),
  openBrowserAsync: jest.fn(async () => ({ type: 'dismiss' })),
  maybeCompleteAuthSession: jest.fn(),
}));

// RN Animated with `useNativeDriver: true` looks up host views through the Fabric
// renderer, which can't see the test renderer's tree ("Unable to find node on an
// unmounted component"). Run every animation on the JS driver under Jest.
{
  const { Animated } = require('react-native');
  for (const name of ['timing', 'spring', 'decay'] as const) {
    const original = Animated[name];
    Animated[name] = (value: unknown, config: Record<string, unknown>) =>
      original(value, { ...config, useNativeDriver: false });
  }
}

// Real i18next with the real locale files, in English (the reference language).
require('../src/lib/i18n');
