import { router } from 'expo-router';
import { Briefcase } from 'lucide-react-native';
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Alert } from 'react-native';

import { errorMessage, parseApiError } from '@/lib/api';
import { joinParts } from '@/lib/format';

import { ConnectedActions, ConnectorCard } from '../../../../components';
import { useDisconnect } from '../../../../connectors.hooks';
import type { ConnectorCardProps } from '../../../../types';
import { bitrixApi, type BitrixAccount } from '../../bitrix24.api';
import { useConnectBitrix } from '../../bitrix24.hooks';
import { checkWebhook } from '../../bitrix24.validation';
import { Bitrix24WebhookField } from '../Bitrix24WebhookField';

export const BITRIX24_NAME = 'Bitrix24';
const TINT = '#2fc6f6';

/** Bitrix24 on the Connectors tab; connects with a pasted inbound webhook URL. */
export function Bitrix24ConnectorCard({ status }: ConnectorCardProps) {
  const { t } = useTranslation();
  const disconnect = useDisconnect({ name: BITRIX24_NAME, disconnect: bitrixApi.disconnect });
  const connectBitrix = useConnectBitrix();
  const [webhookUrl, setWebhookUrl] = useState('');
  // The server's 422/400 code for the webhook, shown under the field until the user edits it.
  const [serverError, setServerError] = useState<string | null>(null);
  const connected = !!status?.connected;
  const account = (status?.account ?? null) as BitrixAccount | null;

  const check = useMemo(() => checkWebhook(webhookUrl), [webhookUrl]);
  // "required" is not an error to show on an untouched field: Connect is simply disabled.
  const errorCode = serverError ?? (check.error && check.error !== 'required' ? check.error : null);
  const fieldError = errorCode ? t(`validation.${errorCode}`, { defaultValue: t('validation.invalid') }) : null;

  const onChangeText = (value: string) => {
    setWebhookUrl(value);
    setServerError(null);
  };

  const submit = () => {
    if (check.error || serverError || connectBitrix.isPending) return;
    connectBitrix.mutate(check.value, {
      onSuccess: () => setWebhookUrl(''),
      onError: (e) => {
        const parsed = parseApiError(e);
        // 422 `fields.webhook_url`, or a 400 the server pinned to the field (host resolves inside, typo domain)
        const fieldCode =
          parsed.fields.webhook_url ?? (parsed.field === 'webhook_url' && parsed.code ? parsed.code : undefined);
        if (fieldCode) setServerError(fieldCode);
        else Alert.alert(BITRIX24_NAME, errorMessage(e, t('bitrix.card.connectFailed')));
      },
    });
  };

  return (
    <ConnectorCard
      name={BITRIX24_NAME}
      icon={Briefcase}
      tint={TINT}
      connected={connected}
      description={t('bitrix.card.description')}
      account={
        connected
          ? { title: joinParts([account?.portal]) || t('bitrix.card.account'), lines: [account?.user_name] }
          : undefined
      }
    >
      {connected ? (
        <ConnectedActions
          openLabel={t('bitrix.card.open')}
          openIcon={Briefcase}
          onOpen={() => router.push('/bitrix')}
          onDisconnect={disconnect.confirm}
          disconnecting={disconnect.isPending}
        />
      ) : (
        <Bitrix24WebhookField
          steps={[t('bitrix.card.step1'), t('bitrix.card.step2'), t('bitrix.card.step3')]}
          value={webhookUrl}
          onChangeText={onChangeText}
          onSubmit={submit}
          error={fieldError}
          canSubmit={!check.error && !serverError && !connectBitrix.isPending}
          loading={connectBitrix.isPending}
          placeholder={t('bitrix.card.webhookPlaceholder')}
        />
      )}
    </ConnectorCard>
  );
}
