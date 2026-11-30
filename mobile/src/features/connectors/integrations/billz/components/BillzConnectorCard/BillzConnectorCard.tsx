import { router } from 'expo-router';
import { Store } from 'lucide-react-native';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Alert } from 'react-native';

import { errorMessage } from '@/lib/api';
import { joinParts } from '@/lib/format';

import { ConnectedActions, ConnectorCard, WebhookField } from '../../../../components';
import { useDisconnect } from '../../../../connectors.hooks';
import type { ConnectorCardProps } from '../../../../types';
import { billzApi, type BillzAccount } from '../../billz.api';
import { useConnectBillz } from '../../billz.hooks';

export const BILLZ_NAME = 'BILLZ';
const TINT = '#4f46e5';

/** BILLZ on the Connectors tab; connects with an integration key the user creates in BILLZ. */
export function BillzConnectorCard({ status }: ConnectorCardProps) {
  const { t } = useTranslation();
  const disconnect = useDisconnect({ name: BILLZ_NAME, disconnect: billzApi.disconnect });
  const connectBillz = useConnectBillz();
  const [secretKey, setSecretKey] = useState('');
  const connected = !!status?.connected;
  const account = (status?.account ?? null) as BillzAccount | null;
  const shops = typeof account?.shops_count === 'number' ? account.shops_count : null;

  const submit = () => {
    const key = secretKey.trim();
    if (!key || connectBillz.isPending) return;
    connectBillz.mutate(key, {
      onSuccess: () => setSecretKey(''),
      onError: (e) => Alert.alert(BILLZ_NAME, errorMessage(e, t('billz.card.connectFailed'))),
    });
  };

  return (
    <ConnectorCard
      name={BILLZ_NAME}
      icon={Store}
      tint={TINT}
      connected={connected}
      description={t('billz.card.description')}
      account={
        connected
          ? {
              title: joinParts([account?.company_name]) || t('billz.card.account'),
              lines: [shops !== null ? t('billz.card.shops', { count: shops }) : null],
            }
          : undefined
      }
    >
      {connected ? (
        <ConnectedActions
          openLabel={t('billz.card.open')}
          openIcon={Store}
          onOpen={() => router.push('/billz')}
          onDisconnect={disconnect.confirm}
          disconnecting={disconnect.isPending}
        />
      ) : (
        <WebhookField
          steps={[t('billz.card.step1'), t('billz.card.step2'), t('billz.card.step3'), t('billz.card.step4')]}
          value={secretKey}
          onChangeText={setSecretKey}
          onSubmit={submit}
          loading={connectBillz.isPending}
          placeholder={t('billz.card.keyPlaceholder')}
        />
      )}
    </ConnectorCard>
  );
}
