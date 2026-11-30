import { useTranslation } from 'react-i18next';
import { Text, View, type TextInputProps } from 'react-native';

import { AppTextInput } from '@/components/AppTextInput';
import { PrimaryButton } from '@/components/PrimaryButton';
import { INSET_SURFACE, LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';

import { useConnectorsScroll } from '../../scrollContext';

export interface WebhookFieldProps {
  /** Numbered "how to get the URL / key" steps above the field. */
  steps: string[];
  value: string;
  onChangeText: (value: string) => void;
  onSubmit: () => void;
  loading?: boolean;
  placeholder?: string;
  /** Translated error under the field (a client rule or the server's field code). */
  error?: string | null;
  /** Whether Connect is enabled; defaults to "the field is not blank". */
  canSubmit?: boolean;
  /** `url` by default; a token or key field passes `default`. */
  keyboardType?: TextInputProps['keyboardType'];
  /** `URL` by default; a token or key field passes `none`. */
  textContentType?: TextInputProps['textContentType'];
  secureTextEntry?: boolean;
  maxLength?: number;
  /** `off` by default: a pasted secret must not be offered as autofill later. */
  autoComplete?: TextInputProps['autoComplete'];
  accessibilityLabel?: string;
}

/**
 * Connect an integration by pasting a webhook URL, an API token or a key: steps, the field
 * with its error, Connect.
 */
export function WebhookField({
  steps,
  value,
  onChangeText,
  onSubmit,
  loading,
  placeholder,
  error,
  canSubmit,
  keyboardType = 'url',
  textContentType = 'URL',
  secureTextEntry,
  maxLength,
  autoComplete = 'off',
  accessibilityLabel,
}: WebhookFieldProps) {
  const { t } = useTranslation();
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
        accessibilityLabel={accessibilityLabel}
        autoCapitalize="none"
        autoCorrect={false}
        autoComplete={autoComplete}
        importantForAutofill="no"
        spellCheck={false}
        keyboardType={keyboardType}
        textContentType={textContentType}
        secureTextEntry={secureTextEntry}
        maxLength={maxLength}
        returnKeyType="done"
        editable={!loading}
        onSubmitEditing={onSubmit}
        onFocus={revealEnd}
        error={error}
        containerClassName="mb-3"
      />
      <PrimaryButton
        size="md"
        label={t('connectors.connect')}
        onPress={onSubmit}
        disabled={!(canSubmit ?? !!value.trim())}
        loading={loading}
      />
    </View>
  );
}
