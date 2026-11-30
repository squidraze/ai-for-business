import { Receipt } from 'lucide-react-native';
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ActivityIndicator, FlatList, RefreshControl, View } from 'react-native';

import { AsyncState } from '@/components/AsyncState';
import { FeatureBoundary } from '@/components/FeatureBoundary';
import { SegmentedSwitch, type SegmentedItem } from '@/components/SegmentedSwitch';
import { SkeletonList } from '@/components/Skeleton';
import { EmptyView } from '@/components/StateView';
import { errorMessage } from '@/lib/api';
import { joinParts } from '@/lib/format';
import { useColors } from '@/lib/theme';

import { NotConnected, RowDivider } from '../../../../components';
import { isNotConnectedError } from '../../../../errors';
import type { BillzSale } from '../../billz.api';
import { useBillzSales, useBillzTotals } from '../../billz.hooks';
import { PERIOD_KEYS, periodRange, type BillzPeriodKey } from '../../billz.period';
import { BILLZ_NAME } from '../BillzConnectorCard';
import { SaleRow } from '../SaleRow';
import { SalesTotalsCard } from '../SalesTotalsCard';

function matches(sale: BillzSale, needle: string): boolean {
  const sellers = Array.isArray(sale.seller_names) ? sale.seller_names : [];
  const haystack = joinParts([sale.customer_name, sale.shop_name, sale.number, sale.cashier_name, ...sellers], ' ');
  return haystack.toLowerCase().includes(needle);
}

/**
 * Sales tab: totals and receipts for today / 7 days / 30 days. BILLZ has no
 * text search over receipts, so `search` filters the receipts already loaded.
 */
export function SalesList({ search, searchPending }: { search: string; searchPending: boolean }) {
  const c = useColors();
  const { t } = useTranslation();
  const [periodKey, setPeriodKey] = useState<BillzPeriodKey>('today');
  const [refreshing, setRefreshing] = useState(false);
  const period = useMemo(() => periodRange(periodKey), [periodKey]);
  const sales = useBillzSales(period);
  const totals = useBillzTotals(period);
  const needle = search.trim().toLowerCase();
  const all = sales.data?.pages.flatMap((page) => page.items ?? []) ?? [];
  const items = needle ? all.filter((sale) => matches(sale, needle)) : all;

  const periods: SegmentedItem<BillzPeriodKey>[] = PERIOD_KEYS.map((key) => ({
    value: key,
    label: t(`billz.period.${key}`),
  }));

  const onRefresh = async () => {
    setRefreshing(true);
    try {
      await Promise.all([sales.refetch(), totals.refetch()]);
    } finally {
      setRefreshing(false);
    }
  };

  return (
    <View style={{ flex: 1 }}>
      <SegmentedSwitch
        items={periods}
        value={periodKey}
        onChange={setPeriodKey}
        containerClassName="px-3.5 pb-2"
      />
      <FeatureBoundary
        name="billz/sales"
        onReset={() => void sales.refetch()}
        resetKey={periodKey}
        fullScreen
      >
        <AsyncState
          query={sales}
          loading={searchPending}
          skeleton={<SkeletonList avatar={false} />}
          error={(error) =>
            isNotConnectedError(error) ? <NotConnected name={BILLZ_NAME} message={errorMessage(error)} /> : null
          }
          refreshing={refreshing}
          onRefresh={() => void onRefresh()}
        >
          <FlatList
            data={items}
            keyExtractor={(item, index) => String(item.id ?? index)}
            contentContainerStyle={{ flexGrow: 1, paddingBottom: 24 }}
            keyboardShouldPersistTaps="handled"
            refreshControl={
              <RefreshControl
                refreshing={refreshing}
                onRefresh={() => void onRefresh()}
                tintColor={c.primary}
                colors={[c.primary]}
              />
            }
            ListHeaderComponent={needle ? undefined : <SalesTotalsCard query={totals} />}
            onEndReached={() => {
              if (sales.hasNextPage && !sales.isFetchingNextPage) void sales.fetchNextPage();
            }}
            onEndReachedThreshold={0.5}
            ListFooterComponent={
              sales.isFetchingNextPage ? <ActivityIndicator style={{ margin: 16 }} color={c.primary} /> : undefined
            }
            ItemSeparatorComponent={() => <RowDivider inset={16} />}
            ListEmptyComponent={
              <EmptyView
                icon={Receipt}
                title={needle ? t('common.nothingFound') : t('billz.noSales')}
                description={needle ? t('billz.noSalesMatch', { query: search }) : t('billz.noSalesText')}
              />
            }
            renderItem={({ item }) => <SaleRow sale={item} />}
          />
        </AsyncState>
      </FeatureBoundary>
    </View>
  );
}
