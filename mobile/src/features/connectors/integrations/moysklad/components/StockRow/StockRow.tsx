import { useTranslation } from 'react-i18next';
import { Text, View } from 'react-native';

import { formatMoney, joinParts } from '@/lib/format';
import { LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';

import type { MoySkladStockItem } from '../../moysklad.api';

const isNumber = (value: unknown): value is number => typeof value === 'number' && !Number.isNaN(value);

/** One product in the stock list: name, codes, available quantity, on hand / reserve and price. */
export function StockRow({ item }: { item: MoySkladStockItem }) {
  const { t } = useTranslation();
  const available = isNumber(item.quantity) ? item.quantity : null;
  // formatMoney without a currency is a null-safe plain number formatter
  const availableText = joinParts([available === null ? '—' : formatMoney(available), item.uom]);
  const price = formatMoney(item.sale_price, item.currency);
  const codes = joinParts([item.code, item.article, item.folder], ' · ');
  const details = joinParts(
    [
      isNumber(item.stock) ? t('moysklad.onHand', { value: formatMoney(item.stock) }) : null,
      isNumber(item.reserve) && item.reserve !== 0 ? t('moysklad.reserved', { value: formatMoney(item.reserve) }) : null,
      isNumber(item.in_transit) && item.in_transit !== 0
        ? t('moysklad.inTransit', { value: formatMoney(item.in_transit) })
        : null,
    ],
    ' · ',
  );
  const outOfStock = available === null || available <= 0;

  return (
    <View className="px-4 py-3">
      <View className="flex-row items-start justify-between">
        <Text className={`mr-3 flex-1 text-[15px] font-semibold ${LABEL_TEXT}`} numberOfLines={2}>
          {item.name || t('moysklad.untitledProduct')}
        </Text>
        <Text
          className={`text-[15px] font-bold ${
            outOfStock ? 'text-red-500 dark:text-red-400' : 'text-green-600 dark:text-green-400'
          }`}
        >
          {availableText}
        </Text>
      </View>
      {codes ? (
        <Text className={`mt-1 text-[13px] ${TERTIARY_LABEL_TEXT}`} numberOfLines={1}>
          {codes}
        </Text>
      ) : null}
      {details || price ? (
        <View className="mt-1 flex-row items-center justify-between">
          <Text className={`mr-2 flex-1 text-[13px] ${TERTIARY_LABEL_TEXT}`} numberOfLines={1}>
            {details}
          </Text>
          {price ? <Text className={`text-sm font-semibold ${LABEL_TEXT}`}>{price}</Text> : null}
        </View>
      ) : null}
    </View>
  );
}
