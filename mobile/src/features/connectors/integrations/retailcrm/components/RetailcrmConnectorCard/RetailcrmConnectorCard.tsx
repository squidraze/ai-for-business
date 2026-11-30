import { router } from 'expo-router';
import { ShoppingBag } from 'lucide-react-native';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Alert, Text, View } from 'react-native';

import { AppTextInput } from '@/components/AppTextInput';
import { PrimaryButton } from '@/components/PrimaryButton';
import { errorMessage } from '@/lib/api';
import { joinParts } from '@/lib/format';
import { INSET_SURFACE, LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';

import { ConnectedActions, ConnectorCard } from '../../../../components';
import { useDisconnect } from '../../../../connectors.hooks';
import { useConnectorsScroll } from '../../../../scrollContext';
import type { ConnectorCardProps } from '../../../../types';
import { retailcrmApi, type RetailcrmAccount } from '../../retailcrm.api';
import { useConnectRetailcrm } from '../../retailcrm.hooks';

export const RETAILCRM_NAME = 'RetailCRM';
const TINT = '#6f3ff5';

/** RetailCRM on the Connectors tab; connects with the system address and an API key. */
export function RetailcrmConnectorCard({ status }: ConnectorCardProps) {
  const { t } = useTranslation();
  const { revealEnd } = useConnectorsScroll();
  const disconnect = useDisconnect({ name: RETAILCRM_NAME, disconnect: retailcrmApi.disconnect });
  const connectRetailcrm = useConnectRetailcrm();
  const [url, setUrl] = useState('');
  const [apiKey, setApiKey] = useState('');
  const connected = !!status?.connected;
  const account = (status?.account ?? null) as RetailcrmAccount | null;
  const sites = Array.isArray(account?.sites) ? account.sites.filter((s) => typeof s === 'string') : [];
  const canSubmit = !!url.trim() && !!apiKey.trim();
  const steps = [t('retailcrm.card.step1'), t('retailcrm.card.step2'), t('retailcrm.card.step3')];

  const submit = () => {
    if (!canSubmit || connectRetailcrm.isPending) return;
    connectRetailcrm.mutate(
      { url: url.trim(), apiKey: apiKey.trim() },
      {
        onSuccess: () => {
          setUrl('');
          setApiKey('');
        },
        onError: (e) => Alert.alert(RETAILCRM_NAME, errorMessage(e, t('retailcrm.card.connectFailed'))),
      },
    );
  };

  return (
    <ConnectorCard
      name={RETAILCRM_NAME}
      icon={ShoppingBag}
      tint={TINT}
      connected={connected}
      description={t('retailcrm.card.description')}
      account={
        connected
          ? {
              title: joinParts([account?.host]) || t('retailcrm.card.account'),
              lines: [sites.length ? t('retailcrm.card.stores', { stores: sites.join(', ') }) : null],
            }
          : undefined
      }
    >
      {connected ? (
        <ConnectedActions
          openLabel={t('retailcrm.card.open')}
          openIcon={ShoppingBag}
          onOpen={() => router.push('/retailcrm')}
          onDisconnect={disconnect.confirm}
          disconnecting={disconnect.isPending}
        />
      ) : (
        <View>
          <View className={`mb-3.5 rounded-xl p-3 ${INSET_SURFACE}`}>
            <Text className={`mb-1 text-sm font-semibold ${LABEL_TEXT}`}>{t('connectors.howToConnect')}</Text>
            {steps.map((step, index) => (
              <View key={step} className="mt-1 flex-row">
                <Text className={`w-5 text-sm leading-5 ${TERTIARY_LABEL_TEXT}`}>{index + 1}.</Text>
                <Text className={`flex-1 text-sm leading-5 ${LABEL_TEXT}`}>{step}</Text>
              </View>
            ))}
          </View>
          <AppTextInput
            label={t('retailcrm.card.urlLabel')}
            value={url}
            onChangeText={setUrl}
            placeholder={t('retailcrm.card.urlPlaceholder')}
            autoCapitalize="none"
            autoCorrect={false}
            keyboardType="url"
            textContentType="URL"
            returnKeyType="next"
            editable={!connectRetailcrm.isPending}
            onFocus={revealEnd}
            containerClassName="mb-3"
          />
          <AppTextInput
            label={t('retailcrm.card.keyLabel')}
            value={apiKey}
            onChangeText={setApiKey}
            placeholder={t('retailcrm.card.keyPlaceholder')}
            autoCapitalize="none"
            autoCorrect={false}
            secureTextEntry
            returnKeyType="done"
            editable={!connectRetailcrm.isPending}
            onSubmitEditing={submit}
            onFocus={revealEnd}
            containerClassName="mb-3"
          />
          <PrimaryButton
            size="md"
            label={t('connectors.connect')}
            onPress={submit}
            disabled={!canSubmit}
            loading={connectRetailcrm.isPending}
          />
        </View>
      )}
    </ConnectorCard>
  );
}
