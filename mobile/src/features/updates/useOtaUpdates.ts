import * as Updates from 'expo-updates';
import { useCallback, useEffect, useRef, useState } from 'react';
import { AppState } from 'react-native';

import { UPDATE_CHECK_INTERVAL_MS } from '@/lib/config';
import { createLogger } from '@/lib/log';
import { reportError } from '@/lib/reportError';

import { OTA_ENABLED, shouldCheckForUpdate } from './updates';

const log = createLogger('updates');

/**
 * Keeps the app on the newest OTA update of its channel.
 *
 * - At launch expo-updates checks and downloads by itself (`checkAutomatically: ON_LOAD`).
 * - When the app returns to the foreground we check again, at most once per
 *   `UPDATE_CHECK_INTERVAL_MS`, and download in the background.
 * - Once an update is downloaded, `isReady` turns true so the UI can offer a
 *   restart. Declining keeps the current bundle; the update applies on the next
 *   cold start anyway.
 *
 * Network failures are expected (offline, captive Wi-Fi) and only logged: the
 * running bundle keeps working, nothing waits on the check.
 */
export function useOtaUpdates() {
  const { isUpdatePending, downloadedUpdate } = Updates.useUpdates();
  const [dismissedId, setDismissedId] = useState<string | null>(null);
  const [isRestarting, setIsRestarting] = useState(false);
  const lastCheckAt = useRef<number | null>(null);
  const busy = useRef(false);

  const checkAndFetch = useCallback(async () => {
    if (!OTA_ENABLED || busy.current) return;
    const now = Date.now();
    if (!shouldCheckForUpdate(lastCheckAt.current, now, UPDATE_CHECK_INTERVAL_MS)) return;
    lastCheckAt.current = now;
    busy.current = true;
    try {
      const result = await Updates.checkForUpdateAsync();
      if (result.isAvailable) await Updates.fetchUpdateAsync();
    } catch (error) {
      log.warn('update check failed', error);
    } finally {
      busy.current = false;
    }
  }, []);

  useEffect(() => {
    if (!OTA_ENABLED) return;
    // The launch check is done by expo-updates itself; count it as the first one.
    lastCheckAt.current = Date.now();
    const sub = AppState.addEventListener('change', (state) => {
      if (state === 'active') void checkAndFetch();
    });
    return () => sub.remove();
  }, [checkAndFetch]);

  // A rollback has no update id; key it by its timestamp instead.
  const pendingId = downloadedUpdate
    ? (downloadedUpdate.updateId ?? `rollback-${downloadedUpdate.createdAt?.getTime?.() ?? ''}`)
    : null;
  const isReady = OTA_ENABLED && isUpdatePending && pendingId !== null && pendingId !== dismissedId;

  const restart = useCallback(async () => {
    setIsRestarting(true);
    try {
      await Updates.reloadAsync();
    } catch (error) {
      reportError(error, { scope: 'updates.reload' });
      setIsRestarting(false);
    }
  }, []);

  const dismiss = useCallback(() => setDismissedId(pendingId), [pendingId]);

  return { isReady, isRestarting, restart, dismiss };
}
