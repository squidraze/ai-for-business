import { router } from 'expo-router';
import { MessageSquareText } from 'lucide-react-native';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Alert, Text, View } from 'react-native';

import { AppTextInput } from '@/components/AppTextInput';
import { PrimaryButton } from '@/components/PrimaryButton';
import { errorMessage } from '@/lib/api';
import { formatMoney, joinParts } from '@/lib/format';
import { INSET_SURFACE, LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';

import { ConnectedActions, ConnectorCard } from '../../../../components';
import { useDisconnect } from '../../../../connectors.hooks';
import { useConnectorsScroll } from '../../../../scrollContext';
import type { ConnectorCardProps } from '../../../../types';
import { eskizApi, type EskizAccount } from '../../eskiz.api';
import { useConnectEskiz } from '../../eskiz.hooks';

export const ESKIZ_NAME = 'Eskiz SMS';
const TINT = '#1d6ff2';

/** Eskiz SMS on the Connectors tab; connects with the email and password of the Eskiz cabinet. */
export function EskizConnectorCard({ status }: ConnectorCardProps) {
  const { t } = useTranslation();
  const { revealEnd } = useConnectorsScroll();
  const disconnect = useDisconnect({ name: ESKIZ_NAME, disconnect: eskizApi.disconnect });
  const connectEskiz = useConnectEskiz();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const connected = !!status?.connected;
  const account = (status?.account ?? null) as EskizAccount | null;
  const balance =
    typeof account?.balance === 'number' ? t('eskiz.card.balance', { amount: formatMoney(account.balance, 'UZS') }) : null;
  const canSubmit = !!email.trim() && !!password;

  const submit = () => {
    if (!canSubmit || connectEskiz.isPending) return;
    connectEskiz.mutate(
      { email: email.trim(), password },
      {
        onSuccess: () => {
          setEmail('');
          setPassword('');
        },
        onError: (e) => Alert.alert(ESKIZ_NAME, errorMessage(e, t('eskiz.card.connectFailed'))),
      },
    );
  };

  const steps = [t('eskiz.card.step1'), t('eskiz.card.step2'), t('eskiz.card.step3')];

  return (
    <ConnectorCard
      name={ESKIZ_NAME}
      icon={MessageSquareText}
      tint={TINT}
      connected={connected}
      description={t('eskiz.card.description')}
      account={
        connected
          ? { title: joinParts([account?.email]) || t('eskiz.card.account'), lines: [account?.name, balance] }
          : undefined
      }
    >
      {connected ? (
        <ConnectedActions
          openLabel={t('eskiz.card.open')}
          openIcon={MessageSquareText}
          onOpen={() => router.push('/eskiz')}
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
            value={email}
            onChangeText={setEmail}
            placeholder={t('eskiz.card.emailPlaceholder')}
            autoCapitalize="none"
            autoCorrect={false}
            autoComplete="email"
            keyboardType="email-address"
            textContentType="username"
            returnKeyType="next"
            editable={!connectEskiz.isPending}
            onFocus={revealEnd}
            containerClassName="mb-2.5"
          />
          <AppTextInput
            value={password}
            onChangeText={setPassword}
            placeholder={t('eskiz.card.passwordPlaceholder')}
            autoCapitalize="none"
            autoCorrect={false}
            autoComplete="password"
            secureTextEntry
            textContentType="password"
            returnKeyType="done"
            editable={!connectEskiz.isPending}
            onSubmitEditing={submit}
            onFocus={revealEnd}
            containerClassName="mb-3"
          />
          <PrimaryButton
            size="md"
            label={t('connectors.connect')}
            onPress={submit}
            disabled={!canSubmit}
            loading={connectEskiz.isPending}
          />
        </View>
      )}
    </ConnectorCard>
  );
}
