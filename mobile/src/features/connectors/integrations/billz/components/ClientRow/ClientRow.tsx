import { useTranslation } from 'react-i18next';
import { Text, TouchableOpacity, View } from 'react-native';

import { Avatar } from '@/components/Avatar';
import { formatMoney, formatPhone, relativeTime } from '@/lib/format';
import { LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';

import type { BillzClient } from '../../billz.api';

/** One customer: name, phone, cashback balance, last purchase. */
export function ClientRow({ client, onPress }: { client: BillzClient; onPress: () => void }) {
  const { t } = useTranslation();
  const name = client.name || t('billz.unnamedClient');
  const phone = formatPhone(Array.isArray(client.phones) ? client.phones[0] : null);
  const balance = typeof client.balance === 'number' && client.balance > 0 ? formatMoney(client.balance) : '';
  const last = relativeTime(client.last_purchase);

  return (
    <TouchableOpacity activeOpacity={0.6} className="flex-row items-center px-4 py-3" onPress={onPress}>
      <Avatar name={name} size={40} />
      <View className="ml-3 flex-1">
        <View className="flex-row items-center justify-between">
          <Text className={`mr-2 flex-1 text-[15px] font-semibold ${LABEL_TEXT}`} numberOfLines={1}>
            {name}
          </Text>
          {last ? <Text className={`text-xs ${TERTIARY_LABEL_TEXT}`}>{last}</Text> : null}
        </View>
        <View className="mt-0.5 flex-row items-center justify-between">
          <Text className={`mr-2 flex-1 text-[13px] ${TERTIARY_LABEL_TEXT}`} numberOfLines={1}>
            {phone || t('billz.noPhone')}
          </Text>
          {balance ? (
            <Text className={`text-[13px] font-medium ${LABEL_TEXT}`}>{t('billz.cashback', { amount: balance })}</Text>
          ) : null}
        </View>
      </View>
    </TouchableOpacity>
  );
}
