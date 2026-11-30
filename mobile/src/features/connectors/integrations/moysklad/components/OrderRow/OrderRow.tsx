import { useTranslation } from 'react-i18next';
import { Text, TouchableOpacity, View } from 'react-native';

import { formatMoney, relativeTime } from '@/lib/format';
import { LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';

import type { MoySkladOrder } from '../../moysklad.api';
import { StatePill } from '../StatePill';

/** One customer order in the list: number, date, status, sum and customer. */
export function OrderRow({ order, onPress }: { order: MoySkladOrder; onPress: () => void }) {
  const { t } = useTranslation();
  const amount = formatMoney(order.sum, order.currency);
  return (
    <TouchableOpacity activeOpacity={0.6} className="px-4 py-3" onPress={onPress}>
      <View className="flex-row items-center justify-between">
        <Text className={`mr-2 flex-1 text-[15px] font-semibold ${LABEL_TEXT}`} numberOfLines={1}>
          {order.name ? t('moysklad.orderNumber', { name: order.name }) : t('moysklad.untitledOrder')}
        </Text>
        <Text className={`text-xs ${TERTIARY_LABEL_TEXT}`}>{relativeTime(order.moment)}</Text>
      </View>
      <View className="mt-1.5 flex-row items-center justify-between">
        <View className="mr-2 shrink">
          <StatePill label={order.state} color={order.state_color} />
        </View>
        {amount ? <Text className={`text-sm font-semibold ${LABEL_TEXT}`}>{amount}</Text> : null}
      </View>
      {order.agent_name ? (
        <Text className={`mt-1.5 text-[13px] ${TERTIARY_LABEL_TEXT}`} numberOfLines={1}>
          {order.agent_name}
        </Text>
      ) : null}
    </TouchableOpacity>
  );
}
