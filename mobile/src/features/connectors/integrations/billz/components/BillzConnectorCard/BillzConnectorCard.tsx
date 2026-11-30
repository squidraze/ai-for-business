import { router } from 'expo-router';
import { Store } from 'lucide-react-native';
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Alert } from 'react-native';

import { errorMessage, parseApiError } from '@/lib/api';
import { joinParts } from '@/lib/format';

import { ConnectedActions, ConnectorCard, WebhookField } from '../../../../components';
import { useDisconnect } from '../../../../connectors.hooks';
import type { ConnectorCardProps } from '../../../../types';
import { validationMessage } from '../../../../validation';
import { billzApi, type BillzAccount } from '../../billz.api';
import { useConnectBillz } from '../../billz.hooks';
import { checkSecretKey, SECRET_MAX } from '../../billz.validation';

export const BILLZ_NAME = 'BILLZ';
const TINT = '#4f46e5';

/** BILLZ on the Connectors tab; connects with an integration key the user creates in BILLZ. */
export function BillzConnectorCard({ status }: ConnectorCardProps) {
  const { t } = useTranslation();
  const disconnect = useDisconnect({ name: BILLZ_NAME, disconnect: billzApi.disconnect });
  const connectBillz = useConnectBillz();
  const [secretKey, setSecretKey] = useState('');
  // The server's 422 code for the key, shown under the field until the user edits it.
  const [serverError, setServerError] = useState<string | null>(null);
  const connected = !!status?.connected;
  const account = (status?.account ?? null) as BillzAccount | null;
  const shops = typeof account?.shops_count === 'number' ? account.shops_count : null;

  const check = useMemo(() => checkSecretKey(secretKey), [secretKey]);
  // "required" is not an error to show on an untouched field: Connect is simply disabled.
  const errorCode = serverError ?? (check.error && check.error !== 'required' ? check.error : null);
  const fieldError = validationMessage(t, errorCode);

  const onChangeText = (value: string) => {
    setSecretKey(value);
    setServerError(null);
  };

  const submit = () => {
    if (check.error || connectBillz.isPending) return;
    connectBillz.mutate(check.value, {
      onSuccess: () => setSecretKey(''),
      onError: (e) => {
        const fieldCode = parseApiError(e).fields.secret_key;
        if (fieldCode) setServerError(fieldCode);
        else Alert.alert(BILLZ_NAME, errorMessage(e, t('billz.card.connectFailed')));
      },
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
          onChangeText={onChangeText}
          onSubmit={submit}
          error={fieldError}
          canSubmit={!check.error && !serverError}
          loading={connectBillz.isPending}
          placeholder={t('billz.card.keyPlaceholder')}
          keyboardType="default"
          textContentType="none"
          // room for pasted surrounding spaces; the rule itself is SECRET_MAX
          maxLength={SECRET_MAX + 16}
        />
      )}
    </ConnectorCard>
  );
}
