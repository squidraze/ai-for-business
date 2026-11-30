import { useTranslation } from 'react-i18next';
import { Text, TouchableOpacity, View } from 'react-native';

import { Avatar } from '@/components/Avatar';
import { formatPhone, joinParts } from '@/lib/format';
import { LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';

import type { RetailcrmCustomer } from '../../retailcrm.api';

/** One customer in a list: avatar, name, phone / email, number of orders. */
export function CustomerRow({ customer, onPress }: { customer: RetailcrmCustomer; onPress: () => void }) {
  const { t } = useTranslation();
  const name = customer.name || t('retailcrm.unnamedCustomer');
  const contact = joinParts([formatPhone(customer.phone), customer.email], ' · ');
  const orders = typeof customer.orders_count === 'number' ? customer.orders_count : null;
  return (
    <TouchableOpacity activeOpacity={0.6} className="flex-row items-center px-4 py-3" onPress={onPress}>
      <Avatar name={name} size={40} />
      <View className="ml-3 flex-1">
        <View className="flex-row items-center justify-between">
          <Text className={`mr-2 flex-1 text-[15px] font-semibold ${LABEL_TEXT}`} numberOfLines={1}>
            {name}
          </Text>
          {orders !== null ? (
            <Text className={`text-xs ${TERTIARY_LABEL_TEXT}`}>{t('retailcrm.ordersCount', { count: orders })}</Text>
          ) : null}
        </View>
        {contact ? (
          <Text className={`mt-0.5 text-[13px] ${TERTIARY_LABEL_TEXT}`} numberOfLines={1}>
            {contact}
          </Text>
        ) : null}
      </View>
    </TouchableOpacity>
  );
}
