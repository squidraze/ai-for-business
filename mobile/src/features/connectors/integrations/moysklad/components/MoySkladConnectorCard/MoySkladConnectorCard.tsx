import { router } from 'expo-router';
import { Warehouse } from 'lucide-react-native';
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Alert } from 'react-native';

import { errorMessage, parseApiError } from '@/lib/api';
import { joinParts } from '@/lib/format';

import { ConnectedActions, ConnectorCard, WebhookField } from '../../../../components';
import { useDisconnect } from '../../../../connectors.hooks';
import type { ConnectorCardProps } from '../../../../types';
import { validationMessage } from '../../../../validation';
import { moyskladApi, type MoySkladAccount } from '../../moysklad.api';
import { useConnectMoySklad } from '../../moysklad.hooks';
import { checkToken, TOKEN_MAX } from '../../moysklad.validation';

export const MOYSKLAD_NAME = 'МойСклад';
const TINT = '#1e6fd9';

/** МойСклад on the Connectors tab; connects with a pasted JSON API access token. */
export function MoySkladConnectorCard({ status }: ConnectorCardProps) {
  const { t } = useTranslation();
  const disconnect = useDisconnect({ name: MOYSKLAD_NAME, disconnect: moyskladApi.disconnect });
  const connectMoySklad = useConnectMoySklad();
  const [token, setToken] = useState('');
  // The server's 422 code for the token, shown under the field until the user edits it.
  const [serverError, setServerError] = useState<string | null>(null);
  const connected = !!status?.connected;
  const account = (status?.account ?? null) as MoySkladAccount | null;

  const check = useMemo(() => checkToken(token), [token]);
  // "required" is not an error to show on an untouched field: Connect is simply disabled.
  const errorCode = serverError ?? (check.error && check.error !== 'required' ? check.error : null);
  const fieldError = validationMessage(t, errorCode);

  const onChangeText = (value: string) => {
    setToken(value);
    setServerError(null);
  };

  const submit = () => {
    if (check.error || connectMoySklad.isPending) return;
    connectMoySklad.mutate(check.value, {
      onSuccess: () => setToken(''),
      onError: (e) => {
        const fieldCode = parseApiError(e).fields.token;
        if (fieldCode) setServerError(fieldCode);
        else Alert.alert(MOYSKLAD_NAME, errorMessage(e, t('moysklad.card.connectFailed')));
      },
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
          onChangeText={onChangeText}
          onSubmit={submit}
          error={fieldError}
          canSubmit={!check.error && !serverError}
          loading={connectMoySklad.isPending}
          placeholder={t('moysklad.card.tokenPlaceholder')}
          keyboardType="default"
          textContentType="none"
          // room for a pasted "Bearer " prefix and surrounding spaces; the rule itself is TOKEN_MAX
          maxLength={TOKEN_MAX + 16}
        />
      )}
    </ConnectorCard>
  );
}
