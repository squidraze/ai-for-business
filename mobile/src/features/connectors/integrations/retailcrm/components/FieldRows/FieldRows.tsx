import { Linking, Text, View } from 'react-native';

import { CARD_SURFACE, LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';

import { RowDivider } from '../../../../components';

export type FieldRow = { key: string; label: string; value?: string | null; href?: string };

/** A card of "label — value" rows; rows without a value are skipped, an empty card isn't drawn. */
export function FieldRows({ rows }: { rows: FieldRow[] }) {
  const visible = rows.filter((row) => !!row.value);
  if (visible.length === 0) return null;
  return (
    <View className={`${CARD_SURFACE} px-4 py-1`}>
      {visible.map((row, index) => (
        <View key={row.key}>
          {index > 0 ? <RowDivider /> : null}
          <View className="flex-row items-start py-[11px]">
            <Text className={`w-[120px] text-sm ${TERTIARY_LABEL_TEXT}`}>{row.label}</Text>
            {row.href ? (
              <Text
                className="flex-1 text-right text-[15px] text-primary"
                onPress={() => void Linking.openURL(row.href!).catch(() => {})}
              >
                {row.value}
              </Text>
            ) : (
              <Text className={`flex-1 text-right text-[15px] ${LABEL_TEXT}`} selectable>
                {row.value}
              </Text>
            )}
          </View>
        </View>
      ))}
    </View>
  );
}

/** `tel:` link for a phone number, or undefined. */
export function telHref(phone?: string | null): string | undefined {
  return typeof phone === 'string' && phone.trim() ? `tel:${phone.replace(/[^\d+]/g, '')}` : undefined;
}

/** `mailto:` link for an email, or undefined. */
export function mailHref(email?: string | null): string | undefined {
  return typeof email === 'string' && email.trim() ? `mailto:${email.trim()}` : undefined;
}
