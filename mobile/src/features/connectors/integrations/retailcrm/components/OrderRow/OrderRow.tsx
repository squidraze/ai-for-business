import { useTranslation } from 'react-i18next';
import { Text, TouchableOpacity, View } from 'react-native';

import { formatMoney, joinParts, relativeTime } from '@/lib/format';
import { LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';

import type { RetailcrmOrder } from '../../retailcrm.api';
import { StatusPill } from '../StatusPill';

/** One order in a list: number, date, status, total, customer. */
export function OrderRow({ order, onPress }: { order: RetailcrmOrder; onPress: () => void }) {
  const { t } = useTranslation();
  const amount = formatMoney(order.total, order.currency);
  const party = joinParts([order.customer_name, order.phone], ' · ');
  return (
    <TouchableOpacity activeOpacity={0.6} className="px-4 py-3" onPress={onPress}>
      <View className="flex-row items-center justify-between">
        <Text className={`mr-2 flex-1 text-[15px] font-semibold ${LABEL_TEXT}`} numberOfLines={1}>
          {t('retailcrm.order', { number: order.number || order.id })}
        </Text>
        <Text className={`text-xs ${TERTIARY_LABEL_TEXT}`}>{relativeTime(order.created_at)}</Text>
      </View>
      <View className="mt-1.5 flex-row items-center justify-between">
        <View className="mr-2 shrink">
          <StatusPill label={order.status_name || order.status} />
        </View>
        {amount ? <Text className={`text-sm font-semibold ${LABEL_TEXT}`}>{amount}</Text> : null}
      </View>
      {party ? (
        <Text className={`mt-1.5 text-[13px] ${TERTIARY_LABEL_TEXT}`} numberOfLines={1}>
          {party}
        </Text>
      ) : null}
    </TouchableOpacity>
  );
}
