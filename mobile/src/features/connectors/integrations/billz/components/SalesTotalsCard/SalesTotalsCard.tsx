import type { UseQueryResult } from '@tanstack/react-query';
import { RotateCw } from 'lucide-react-native';
import { useTranslation } from 'react-i18next';
import { Text, View } from 'react-native';

import { FeatureBoundary } from '@/components/FeatureBoundary';
import { PrimaryButton } from '@/components/PrimaryButton';
import { Skeleton } from '@/components/Skeleton';
import { errorMessage } from '@/lib/api';
import { formatMoney, joinParts } from '@/lib/format';
import { CARD_SURFACE, LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';
import { useColors } from '@/lib/theme';

import { RowDivider } from '../../../../components';
import type { BillzTotals } from '../../billz.api';

/** Totals for the selected period above the receipts list; its own loading / error states. */
export function SalesTotalsCard({ query }: { query: UseQueryResult<BillzTotals> }) {
  return (
    <FeatureBoundary name="billz/sales-totals" onReset={() => void query.refetch()}>
      <View className={`mx-4 mb-2 mt-1 p-4 ${CARD_SURFACE}`}>
        <TotalsBody query={query} />
      </View>
    </FeatureBoundary>
  );
}

function TotalsBody({ query }: { query: UseQueryResult<BillzTotals> }) {
  const c = useColors();
  const { t } = useTranslation();

  if (query.isLoading)
    return (
      <View style={{ gap: 10 }}>
        <Skeleton width={120} height={12} />
        <Skeleton width={180} height={24} radius={8} />
        <Skeleton width="70%" height={12} />
      </View>
    );

  if (!query.data)
    return (
      <View>
        <Text className={`text-sm ${TERTIARY_LABEL_TEXT}`}>
          {query.isError ? errorMessage(query.error) : t('billz.totalsUnavailable')}
        </Text>
        <PrimaryButton
          size="xs"
          label={t('common.retry')}
          icon={RotateCw}
          onPress={() => void query.refetch()}
          loading={query.isFetching}
          className="mt-3"
          colorClassName="bg-zinc-200 dark:bg-zinc-800"
          textClassName="text-zinc-800 dark:text-zinc-50"
          iconColor={c.text}
        />
      </View>
    );

  const d = query.data;
  const payments = Array.isArray(d.payments) ? d.payments.filter((p) => typeof p.sum === 'number' && p.sum) : [];
  const counts = joinParts(
    [
      typeof d.items_sold === 'number' ? t('billz.itemsSold', { qty: formatMoney(d.items_sold) }) : null,
      d.items_returned ? t('billz.itemsReturned', { qty: formatMoney(d.items_returned) }) : null,
    ],
    ' · ',
  );

  return (
    <View>
      <Text className={`text-[13px] ${TERTIARY_LABEL_TEXT}`}>{t('billz.grossSales')}</Text>
      <Text className={`mt-0.5 text-[26px] font-bold ${LABEL_TEXT}`}>{formatMoney(d.gross_sales ?? 0)}</Text>
      {counts ? <Text className={`mt-1 text-[13px] ${TERTIARY_LABEL_TEXT}`}>{counts}</Text> : null}
      {payments.length > 0 ? (
        <View className="mt-3">
          {payments.map((p, index) => (
            <View key={`${p.type ?? ''}-${index}`}>
              {index > 0 ? <RowDivider /> : null}
              <View className="flex-row items-center justify-between py-2">
                <Text className={`text-sm ${TERTIARY_LABEL_TEXT}`}>{p.type || t('billz.otherPayment')}</Text>
                <Text className={`text-sm font-medium ${LABEL_TEXT}`}>{formatMoney(p.sum)}</Text>
              </View>
            </View>
          ))}
        </View>
      ) : null}
    </View>
  );
}
