import { ArrowUp } from 'lucide-react-native';
import { useTranslation } from 'react-i18next';
import { StyleSheet, TextInput, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { FieldError } from '@/components/FieldError';
import { PrimaryButton } from '@/components/PrimaryButton';
import { useColors } from '@/lib/theme';

export interface ComposerBarProps {
  value: string;
  onChangeText: (value: string) => void;
  onSend: () => void;
  sending?: boolean;
  placeholder?: string;
  /** Translated error above the field (a client rule or the server's field code); Send is disabled while set. */
  error?: string | null;
  /** Hard cap on typed / pasted characters (leave room above the rule so `too_long` can still show). */
  maxLength?: number;
}

/**
 * The bottom bar of a conversation-like screen (a Telegram chat, CRM comments):
 * a growing text field and Send, with the draft's error line on top. A raw
 * `TextInput` is allowed here because it is a chat composer (CLAUDE.md).
 */
export function ComposerBar({
  value,
  onChangeText,
  onSend,
  sending = false,
  placeholder,
  error,
  maxLength,
}: ComposerBarProps) {
  const c = useColors();
  const { t } = useTranslation();
  const insets = useSafeAreaInsets();
  return (
    <View
      style={[
        styles.bar,
        { backgroundColor: c.card, borderTopColor: c.border, paddingBottom: Math.max(insets.bottom, 8) },
      ]}
    >
      <FieldError message={error} className="mb-1.5" />
      <View style={styles.row}>
        <TextInput
          value={value}
          onChangeText={onChangeText}
          placeholder={placeholder}
          placeholderTextColor={c.muted}
          multiline
          maxLength={maxLength}
          editable={!sending}
          accessibilityHint={error || undefined}
          style={[styles.input, { backgroundColor: c.inputBg, color: c.text }]}
        />
        <PrimaryButton
          size="xs"
          label={t('connectors.send')}
          icon={ArrowUp}
          onPress={onSend}
          disabled={!value.trim() || !!error}
          loading={sending}
          className="ml-2 px-3"
        />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  bar: {
    paddingHorizontal: 10,
    paddingTop: 8,
    borderTopWidth: StyleSheet.hairlineWidth,
  },
  row: {
    flexDirection: 'row',
    alignItems: 'flex-end',
  },
  input: {
    flex: 1,
    minHeight: 40,
    maxHeight: 120,
    borderRadius: 20,
    paddingHorizontal: 14,
    paddingTop: 10,
    paddingBottom: 10,
    fontSize: 16,
  },
});
