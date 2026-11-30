/**
 * React Native's preset resolver, wrapped by Reanimated 4 / Worklets' resolver,
 * which picks their web (JS) implementations instead of the native ones.
 */
const rnResolver = require('@react-native/jest-preset/jest/resolver');
const reanimatedResolver = require('react-native-reanimated/jest/resolver');

module.exports = (request, options) =>
  reanimatedResolver(request, {
    ...options,
    defaultResolver: (req, opts) => rnResolver(req, { ...opts, defaultResolver: options.defaultResolver }),
  });
