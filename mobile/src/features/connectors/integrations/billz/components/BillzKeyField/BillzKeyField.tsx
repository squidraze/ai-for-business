import { useTranslation } from 'react-i18next';
import { Text, View } from 'react-native';

import { AppTextInput } from '@/components/AppTextInput';
import { PrimaryButton } from '@/components/PrimaryButton';
import { INSET_SURFACE, LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';
import { useColors } from '@/lib/theme';

import { useConnectorsScroll } from '../../../../scrollContext';
import { SECRET_MAX } from '../../billz.validation';

export interface BillzKeyFieldProps {
  /** Numbered "how to create the key" steps above the field. */
  steps: string[];
  value: string;
  onChangeText: (value: string) => void;
  onSubmit: () => void;
  /** Translated error under the field (client rule or the server's 422 `fields.secret_key`). */
  error?: string | null;
  /** Connect stays disabled while the key breaks a rule. */
  canSubmit: boolean;
  loading?: boolean;
  placeholder?: string;
}

/**
 * The connect form of the BILLZ card: steps, the integration key field with its error, Connect.
 * Same look as the shared WebhookField, plus a field error and a validity-driven button.
 */
export function BillzKeyField({
  steps,
  value,
  onChangeText,
  onSubmit,
  error,
  canSubmit,
  loading,
  placeholder,
}: BillzKeyFieldProps) {
  const { t } = useTranslation();
  const c = useColors();
  const { revealEnd } = useConnectorsScroll();
  return (
    <View>
      {steps.length > 0 ? (
        <View className={`mb-3.5 rounded-xl p-3 ${INSET_SURFACE}`}>
          <Text className={`mb-1 text-sm font-semibold ${LABEL_TEXT}`}>{t('connectors.howToConnect')}</Text>
          {steps.map((step, index) => (
            <View key={step} className="mt-1 flex-row">
              <Text className={`w-5 text-sm leading-5 ${TERTIARY_LABEL_TEXT}`}>{index + 1}.</Text>
              <Text className={`flex-1 text-sm leading-5 ${LABEL_TEXT}`}>{step}</Text>
            </View>
          ))}
        </View>
      ) : null}
      <AppTextInput
        value={value}
        onChangeText={onChangeText}
        placeholder={placeholder}
        autoCapitalize="none"
        autoCorrect={false}
        autoComplete="off"
        importantForAutofill="no"
        spellCheck={false}
        secureTextEntry={false}
        // room for pasted surrounding spaces; the rule itself is SECRET_MAX
        maxLength={SECRET_MAX + 16}
        returnKeyType="done"
        editable={!loading}
        onSubmitEditing={onSubmit}
        onFocus={revealEnd}
        containerClassName={error ? 'mb-1.5' : 'mb-3'}
      />
      {error ? (
        <Text accessibilityRole="alert" className="mb-3 px-1 text-sm" style={{ color: c.danger }}>
          {error}
        </Text>
      ) : null}
      <PrimaryButton
        size="md"
        label={t('connectors.connect')}
        onPress={onSubmit}
        disabled={!canSubmit}
        loading={loading}
      />
    </View>
  );
}
