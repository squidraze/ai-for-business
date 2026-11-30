import { router } from 'expo-router';
import { MessageSquareText } from 'lucide-react-native';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Alert, Text, View } from 'react-native';

import { AppTextInput } from '@/components/AppTextInput';
import { PrimaryButton } from '@/components/PrimaryButton';
import { errorMessage, parseApiError } from '@/lib/api';
import { formatMoney, joinParts } from '@/lib/format';
import { INSET_SURFACE, LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';
import { useColors } from '@/lib/theme';

import { ConnectedActions, ConnectorCard } from '../../../../components';
import { useDisconnect } from '../../../../connectors.hooks';
import { useConnectorsScroll } from '../../../../scrollContext';
import type { ConnectorCardProps } from '../../../../types';
import { eskizApi, type EskizAccount } from '../../eskiz.api';
import { useConnectEskiz } from '../../eskiz.hooks';
import {
  ESKIZ_EMAIL_MAX,
  ESKIZ_PASSWORD_MAX,
  eskizConnectServerErrors,
  normalizeEskizEmail,
  validateEskizConnect,
} from '../../eskiz.validation';

export const ESKIZ_NAME = 'Eskiz SMS';
const TINT = '#1d6ff2';

/** Eskiz SMS on the Connectors tab; connects with the email and password of the Eskiz cabinet. */
export function EskizConnectorCard({ status }: ConnectorCardProps) {
  const { t } = useTranslation();
  const c = useColors();
  const { revealEnd } = useConnectorsScroll();
  const disconnect = useDisconnect({ name: ESKIZ_NAME, disconnect: eskizApi.disconnect });
  const connectEskiz = useConnectEskiz();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  // A field's own error shows once it was left (blur) or a submit was tried; a server 422 code
  // shows until that field is edited.
  const [touched, setTouched] = useState({ email: false, password: false });
  const [serverErrors, setServerErrors] = useState<{ email: string | null; password: string | null }>({
    email: null,
    password: null,
  });
  const connected = !!status?.connected;
  const account = (status?.account ?? null) as EskizAccount | null;
  const balance =
    typeof account?.balance === 'number' ? t('eskiz.card.balance', { amount: formatMoney(account.balance, 'UZS') }) : null;
  const localErrors = validateEskizConnect(email, password);
  const canSubmit = !localErrors.email && !localErrors.password;
  const emailCode = serverErrors.email ?? (touched.email ? localErrors.email : null);
  const passwordCode = serverErrors.password ?? (touched.password ? localErrors.password : null);

  const submit = () => {
    if (connectEskiz.isPending) return;
    if (!canSubmit) {
      setTouched({ email: true, password: true });
      return;
    }
    connectEskiz.mutate(
      { email: normalizeEskizEmail(email), password },
      {
        onSuccess: () => {
          setEmail('');
          setPassword('');
          setTouched({ email: false, password: false });
        },
        onError: (e) => {
          const fields = eskizConnectServerErrors(parseApiError(e).fields);
          if (fields.email || fields.password) {
            setServerErrors(fields);
            return;
          }
          Alert.alert(ESKIZ_NAME, errorMessage(e, t('eskiz.card.connectFailed')));
        },
      },
    );
  };

  const fieldError = (code: string | null) =>
    code ? (
      <Text className="mb-2.5 -mt-1.5 px-1 text-[13px]" style={{ color: c.danger }} accessibilityLiveRegion="polite">
        {t(`validation.${code}`, { defaultValue: t('validation.invalid') })}
      </Text>
    ) : null;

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
            onChangeText={(value) => {
              setEmail(value);
              setServerErrors((prev) => ({ ...prev, email: null }));
            }}
            onBlur={() => setTouched((prev) => ({ ...prev, email: true }))}
            maxLength={ESKIZ_EMAIL_MAX + 20}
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
          {fieldError(emailCode)}
          <AppTextInput
            value={password}
            onChangeText={(value) => {
              setPassword(value);
              setServerErrors((prev) => ({ ...prev, password: null }));
            }}
            onBlur={() => setTouched((prev) => ({ ...prev, password: true }))}
            maxLength={ESKIZ_PASSWORD_MAX + 1}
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
          {fieldError(passwordCode)}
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
