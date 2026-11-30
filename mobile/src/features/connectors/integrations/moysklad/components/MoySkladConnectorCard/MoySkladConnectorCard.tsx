import { router } from 'expo-router';
import { Warehouse } from 'lucide-react-native';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Alert } from 'react-native';

import { errorMessage } from '@/lib/api';
import { joinParts } from '@/lib/format';

import { ConnectedActions, ConnectorCard, WebhookField } from '../../../../components';
import { useDisconnect } from '../../../../connectors.hooks';
import type { ConnectorCardProps } from '../../../../types';
import { moyskladApi, type MoySkladAccount } from '../../moysklad.api';
import { useConnectMoySklad } from '../../moysklad.hooks';

export const MOYSKLAD_NAME = 'МойСклад';
const TINT = '#1e6fd9';

/** МойСклад on the Connectors tab; connects with a pasted JSON API access token. */
export function MoySkladConnectorCard({ status }: ConnectorCardProps) {
  const { t } = useTranslation();
  const disconnect = useDisconnect({ name: MOYSKLAD_NAME, disconnect: moyskladApi.disconnect });
  const connectMoySklad = useConnectMoySklad();
  const [token, setToken] = useState('');
  const connected = !!status?.connected;
  const account = (status?.account ?? null) as MoySkladAccount | null;

  const submit = () => {
    const value = token.trim();
    if (!value || connectMoySklad.isPending) return;
    connectMoySklad.mutate(value, {
      onSuccess: () => setToken(''),
      onError: (e) => Alert.alert(MOYSKLAD_NAME, errorMessage(e, t('moysklad.card.connectFailed'))),
    });
  };

  return (
    <ConnectorCard
      name={MOYSKLAD_NAME}
      icon={Warehouse}
      tint={TINT}
      connected={connected}
      description={t('moysklad.card.description')}
      account={
        connected
          ? {
              title: joinParts([account?.organization]) || t('moysklad.card.account'),
              lines: [account?.user_name, account?.login],
            }
          : undefined
      }
    >
      {connected ? (
        <ConnectedActions
          openLabel={t('moysklad.card.open')}
          openIcon={Warehouse}
          onOpen={() => router.push('/moysklad')}
          onDisconnect={disconnect.confirm}
          disconnecting={disconnect.isPending}
        />
      ) : (
        <WebhookField
          steps={[t('moysklad.card.step1'), t('moysklad.card.step2'), t('moysklad.card.step3')]}
          value={token}
          onChangeText={setToken}
          onSubmit={submit}
          loading={connectMoySklad.isPending}
          placeholder={t('moysklad.card.tokenPlaceholder')}
        />
      )}
    </ConnectorCard>
  );
}
