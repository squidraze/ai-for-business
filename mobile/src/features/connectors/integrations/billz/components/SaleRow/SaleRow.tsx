import { useTranslation } from 'react-i18next';
import { Text, View } from 'react-native';

import { formatMoney, joinParts, relativeTime } from '@/lib/format';
import { LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';

import type { BillzSale } from '../../billz.api';

const TYPE_KEYS: Record<string, string> = {
  SALE: 'billz.saleType.sale',
  RETURN: 'billz.saleType.return',
  EXCHANGE: 'billz.saleType.exchange',
};

/** One receipt: type, number, shop, customer, total and how it was paid. */
export function SaleRow({ sale }: { sale: BillzSale }) {
  const { t } = useTranslation();
  const typeKey = typeof sale.type === 'string' ? TYPE_KEYS[sale.type] : undefined;
  const isReturn = sale.type === 'RETURN';
  const total = formatMoney(sale.total ?? sale.gross_sales);
  const payments = Array.isArray(sale.payments) ? sale.payments : [];
  const paidBy = joinParts(
    payments.map((p) => joinParts([p.type, formatMoney(p.sum)], ' ')),
    ' · ',
  );
  const sellers = Array.isArray(sale.seller_names) ? sale.seller_names : [];
  const who = joinParts([sale.shop_name, sale.customer_name, sellers[0]], ' · ');

  return (
    <View className="px-4 py-3">
      <View className="flex-row items-center justify-between">
        <Text className={`mr-2 flex-1 text-[15px] font-semibold ${LABEL_TEXT}`} numberOfLines={1}>
          {joinParts([typeKey ? t(typeKey) : sale.type, sale.number ? `#${sale.number}` : null], ' ')}
        </Text>
        <Text className={`text-xs ${TERTIARY_LABEL_TEXT}`}>{relativeTime(sale.date)}</Text>
      </View>
      <View className="mt-1 flex-row items-center justify-between">
        <Text className={`mr-2 flex-1 text-[13px] ${TERTIARY_LABEL_TEXT}`} numberOfLines={1}>
          {who || t('billz.noCustomer')}
        </Text>
        {total ? (
          <Text
            className={`text-sm font-semibold ${isReturn ? 'text-red-600 dark:text-red-400' : LABEL_TEXT}`}
          >
            {isReturn ? `−${total}` : total}
          </Text>
        ) : null}
      </View>
      {paidBy ? (
        <Text className={`mt-1 text-[13px] ${TERTIARY_LABEL_TEXT}`} numberOfLines={1}>
          {paidBy}
        </Text>
      ) : null}
    </View>
  );
}
