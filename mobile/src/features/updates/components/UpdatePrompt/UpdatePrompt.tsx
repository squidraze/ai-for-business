import { DownloadCloud } from 'lucide-react-native';
import { useTranslation } from 'react-i18next';

import { PermissionDialog } from '@/components/PermissionDialog';

import { useOtaUpdates } from '../../useOtaUpdates';

/**
 * "A new version is ready — restart?" Shown once a downloaded OTA update waits
 * to be applied. Reuses the app's two-button dialog (not a swipeable sheet: a
 * flick must not count as an answer).
 */
export function UpdatePrompt() {
  const { t } = useTranslation();
  const { isReady, isRestarting, restart, dismiss } = useOtaUpdates();

  return (
    <PermissionDialog
      isOpen={isReady}
      icon={DownloadCloud}
      title={t('updates.title')}
      message={t('updates.message')}
      confirmLabel={t('updates.restart')}
      onConfirm={() => void restart()}
      dismissLabel={t('updates.later')}
      onDismiss={dismiss}
      isSubmitting={isRestarting}
    />
  );
}
