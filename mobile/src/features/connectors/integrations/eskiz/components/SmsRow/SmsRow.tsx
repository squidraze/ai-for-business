import { useTranslation } from 'react-i18next';
import { Text, View } from 'react-native';

import { Skeleton } from '@/components/Skeleton';
import { formatMoney, formatPhone, joinParts, relativeTime } from '@/lib/format';
import { LABEL_TEXT, SECONDARY_LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';

import type { EskizSms } from '../../eskiz.api';

type Tone = 'success' | 'danger' | 'neutral';

const DELIVERED = new Set(['DELIVERED', 'DELIVRD', 'PARTDELIVERED']);
const FAILED = new Set(['REJECTED', 'REJECTD', 'UNDELIV', 'UNDELIVERABLE', 'EXPIRED', 'DELETED']);

function toneOf(status: string): Tone {
  if (DELIVERED.has(status)) return 'success';
  if (FAILED.has(status)) return 'danger';
  return 'neutral';
}

const PILL: Record<Tone, { box: string; text: string }> = {
  success: { box: 'bg-green-500/15', text: 'text-green-600 dark:text-green-400' },
  danger: { box: 'bg-red-500/15', text: 'text-red-600 dark:text-red-400' },
  neutral: { box: 'bg-zinc-100 dark:bg-zinc-800', text: TERTIARY_LABEL_TEXT },
};

/** Translated name of an Eskiz status; an unknown one is shown as it came. */
function useStatusLabel(status: string): string {
  const { t, i18n } = useTranslation();
  const key = `eskiz.status.${status}`;
  return i18n.exists(key) ? t(key) : status;
}

/** One sent SMS: recipient, delivery status, text, sender and cost. */
export function SmsRow({ sms }: { sms: EskizSms }) {
  const status = typeof sms.status === 'string' ? sms.status.toUpperCase() : '';
  const label = useStatusLabel(status);
  const pill = PILL[toneOf(status)];
  const meta = joinParts([sms.sender, formatMoney(sms.cost, 'UZS')], ' · ');

  return (
    <View className="px-4 py-3">
      <View className="flex-row items-center justify-between">
        <Text className={`mr-2 flex-1 text-[15px] font-semibold ${LABEL_TEXT}`} numberOfLines={1}>
          {formatPhone(sms.to) || '—'}
        </Text>
        <Text className={`text-xs ${TERTIARY_LABEL_TEXT}`}>{relativeTime(sms.sent_at)}</Text>
      </View>
      {typeof sms.text === 'string' && sms.text ? (
        <Text className={`mt-1 text-sm leading-5 ${SECONDARY_LABEL_TEXT}`} numberOfLines={3} selectable>
          {sms.text}
        </Text>
      ) : null}
      <View className="mt-1.5 flex-row items-center justify-between">
        {status ? (
          <View className={`self-start rounded-full px-2 py-0.5 ${pill.box}`}>
            <Text className={`text-xs font-semibold ${pill.text}`}>{label}</Text>
          </View>
        ) : (
          <View />
        )}
        {meta ? <Text className={`ml-2 text-xs ${TERTIARY_LABEL_TEXT}`}>{meta}</Text> : null}
      </View>
    </View>
  );
}

/** Loading placeholder in the shape of SMS rows. */
export function SmsRowSkeleton({ count = 6 }: { count?: number }) {
  return (
    <View accessibilityRole="progressbar" accessibilityState={{ busy: true }}>
      {Array.from({ length: count }).map((_, index) => (
        <View key={index} className="px-4 py-3">
          <View className="flex-row justify-between">
            <Skeleton width="40%" height={14} />
            <Skeleton width={36} height={10} />
          </View>
          <Skeleton width="90%" style={{ marginTop: 10 }} />
          <Skeleton width="65%" style={{ marginTop: 6 }} />
          <Skeleton width={72} height={18} radius={9} style={{ marginTop: 10 }} />
        </View>
      ))}
    </View>
  );
}
