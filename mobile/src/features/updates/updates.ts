import * as Updates from 'expo-updates';

/**
 * OTA updates are live only in release builds that carry an update URL.
 * In `expo start` (dev client / Expo Go) the bundle comes from Metro instead.
 */
export const OTA_ENABLED = Updates.isEnabled && !__DEV__;

/** True when enough time has passed since the last foreground check. */
export function shouldCheckForUpdate(lastCheckAt: number | null, now: number, intervalMs: number): boolean {
  return lastCheckAt === null || now - lastCheckAt >= intervalMs;
}

export interface RunningBundle {
  channel?: string | null;
  updateId?: string | null;
  isEmbeddedLaunch?: boolean;
}

/**
 * Short label for a JS bundle ("preview · 1a2b3c4"), so a tester can tell which
 * OTA update they run. The update id is left out for the bundle embedded in the
 * build. Null when there is nothing to show.
 */
export function formatUpdateLabel({ channel, updateId, isEmbeddedLaunch }: RunningBundle): string | null {
  const parts: string[] = [];
  if (typeof channel === 'string' && channel) parts.push(channel);
  if (!isEmbeddedLaunch && typeof updateId === 'string' && updateId) parts.push(updateId.slice(0, 7));
  return parts.length ? parts.join(' · ') : null;
}

/** Label for the bundle running right now; null in dev and when updates are off. */
export function runningUpdateLabel(): string | null {
  if (!OTA_ENABLED) return null;
  return formatUpdateLabel({
    channel: Updates.channel,
    updateId: Updates.updateId,
    isEmbeddedLaunch: Updates.isEmbeddedLaunch,
  });
}
