import { useQueryClient } from '@tanstack/react-query';
import { router } from 'expo-router';
import * as WebBrowser from 'expo-web-browser';
import { FileSpreadsheet, Table2 } from 'lucide-react-native';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Alert } from 'react-native';

import { PrimaryButton } from '@/components/PrimaryButton';
import { errorMessage } from '@/lib/api';

import { ConnectedActions, ConnectorCard } from '../../../../components';
import { invalidateConnectors, useDisconnect } from '../../../../connectors.hooks';
import type { ConnectorCardProps } from '../../../../types';
import { googleSheetsApi, type GoogleSheetsAccount } from '../../google_sheets.api';

export const GOOGLE_SHEETS_NAME = 'Google Sheets';
/** Brand colour of the logo tile (the same in both themes, like the other brand tiles). */
const TINT = '#0f9d58';
/** Google OAuth returns here (the Connectors tab); the tab re-reads the status. */
const SHEETS_REDIRECT = 'forbusiness://connectors';

/** Google Sheets on the Connectors tab; connects through Google OAuth in the browser. */
export function GoogleSheetsConnectorCard({ status }: ConnectorCardProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const disconnect = useDisconnect({ name: GOOGLE_SHEETS_NAME, disconnect: googleSheetsApi.disconnect });
  const [busy, setBusy] = useState(false);
  const connected = !!status?.connected;
  const email = (status?.account as GoogleSheetsAccount | null)?.email;

  const connect = async () => {
    setBusy(true);
    try {
      const url = await googleSheetsApi.authUrl();
      await WebBrowser.openAuthSessionAsync(url, SHEETS_REDIRECT);
    } catch (e) {
      Alert.alert(GOOGLE_SHEETS_NAME, errorMessage(e, t('sheets.card.signInFailed')));
    } finally {
      setBusy(false);
      void invalidateConnectors(queryClient);
    }
  };

  return (
    <ConnectorCard
      name={GOOGLE_SHEETS_NAME}
      icon={FileSpreadsheet}
      tint={TINT}
      connected={connected}
      description={t('sheets.card.description')}
      account={connected ? { title: (typeof email === 'string' && email) || t('sheets.card.account') } : undefined}
    >
      {connected ? (
        <ConnectedActions
          openLabel={t('sheets.card.open')}
          openIcon={Table2}
          onOpen={() => router.push('/sheets')}
          onDisconnect={disconnect.confirm}
          disconnecting={disconnect.isPending}
        />
      ) : (
        <PrimaryButton size="md" label={t('sheets.card.connect')} onPress={() => void connect()} loading={busy} />
      )}
    </ConnectorCard>
  );
}
