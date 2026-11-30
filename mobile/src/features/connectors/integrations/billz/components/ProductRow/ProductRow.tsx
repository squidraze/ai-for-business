import { useTranslation } from 'react-i18next';
import { Text, View } from 'react-native';

import { formatMoney, joinParts } from '@/lib/format';
import { LABEL_TEXT, SECONDARY_LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';

import type { BillzProduct } from '../../billz.api';

const MAX_SHOPS = 3;

/** One product: name, SKU / brand, price and stock in each shop. */
export function ProductRow({ product }: { product: BillzProduct }) {
  const { t } = useTranslation();
  const price = formatMoney(product.price, product.currency);
  const unit = typeof product.unit === 'string' ? product.unit : '';
  const total = typeof product.total_stock === 'number' ? product.total_stock : 0;
  const stocks = Array.isArray(product.stocks) ? product.stocks : [];
  const shown = stocks.slice(0, MAX_SHOPS);
  const meta = joinParts([product.sku, product.brand], ' · ');
  const outOfStock = total <= 0;

  return (
    <View className="px-4 py-3">
      <View className="flex-row items-start justify-between">
        <Text className={`mr-2 flex-1 text-[15px] font-semibold ${LABEL_TEXT}`} numberOfLines={2}>
          {product.name || t('billz.untitledProduct')}
        </Text>
        {price ? <Text className={`text-sm font-semibold ${LABEL_TEXT}`}>{price}</Text> : null}
      </View>
      {meta ? (
        <Text className={`mt-0.5 text-[13px] ${TERTIARY_LABEL_TEXT}`} numberOfLines={1}>
          {meta}
        </Text>
      ) : null}
      <View className="mt-1.5 flex-row items-center">
        <View
          className={`rounded-full px-2 py-0.5 ${outOfStock ? 'bg-red-500/15' : 'bg-green-500/15'}`}
        >
          <Text
            className={`text-xs font-semibold ${
              outOfStock ? 'text-red-600 dark:text-red-400' : 'text-green-700 dark:text-green-400'
            }`}
          >
            {outOfStock
              ? t('billz.outOfStock')
              : t('billz.inStock', { qty: joinParts([formatMoney(total), unit], ' ') })}
          </Text>
        </View>
      </View>
      {shown.length > 1 ? (
        <View className="mt-1.5">
          {shown.map((stock, index) => (
            <Text
              key={stock.shop_id ?? String(index)}
              className={`text-[13px] ${SECONDARY_LABEL_TEXT}`}
              numberOfLines={1}
            >
              {joinParts([stock.shop_name, formatMoney(stock.qty ?? 0)], ': ')}
            </Text>
          ))}
          {stocks.length > MAX_SHOPS ? (
            <Text className={`text-[13px] ${TERTIARY_LABEL_TEXT}`}>
              {t('billz.moreShops', { count: stocks.length - MAX_SHOPS })}
            </Text>
          ) : null}
        </View>
      ) : null}
    </View>
  );
}
