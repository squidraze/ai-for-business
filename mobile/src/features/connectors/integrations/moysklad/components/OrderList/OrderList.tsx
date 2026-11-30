import { router } from 'expo-router';
import { ShoppingCart } from 'lucide-react-native';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ActivityIndicator, FlatList, RefreshControl } from 'react-native';

import { AsyncState } from '@/components/AsyncState';
import { FeatureBoundary } from '@/components/FeatureBoundary';
import { SkeletonList } from '@/components/Skeleton';
import { EmptyView } from '@/components/StateView';
import { errorMessage } from '@/lib/api';
import { useColors } from '@/lib/theme';

import { NotConnected, RowDivider } from '../../../../components';
import { isNotConnectedError } from '../../../../errors';
import { useMoySkladOrders } from '../../moysklad.hooks';
import { MOYSKLAD_NAME } from '../MoySkladConnectorCard';
import { OrderRow } from '../OrderRow';

/** The Orders page of the МойСклад pager: customer orders matching `search`, newest first. */
export function OrderList({
  search,
  searchPending,
}: {
  /** Debounced, trimmed query. */
  search: string;
  /** The typed query hasn't been debounced yet: show the skeleton right away. */
  searchPending: boolean;
}) {
  const c = useColors();
  const { t } = useTranslation();
  const [refreshing, setRefreshing] = useState(false);
  const query = useMoySkladOrders(search);
  const items = query.data?.pages.flatMap((page) => page.items ?? []) ?? [];

  const onRefresh = async () => {
    setRefreshing(true);
    try {
      await query.refetch();
    } finally {
      setRefreshing(false);
    }
  };

  return (
    <FeatureBoundary name="moysklad/orders" onReset={() => void query.refetch()} fullScreen>
      <AsyncState
        query={query}
        loading={searchPending}
        skeleton={<SkeletonList avatar={false} />}
        error={(error) =>
          isNotConnectedError(error) ? <NotConnected name={MOYSKLAD_NAME} message={errorMessage(error)} /> : null
        }
        refreshing={refreshing}
        onRefresh={() => void onRefresh()}
      >
        <FlatList
          data={items}
          keyExtractor={(item, index) => `${item.id || 'order'}-${index}`}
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
          onEndReached={() => {
            if (query.hasNextPage && !query.isFetchingNextPage) void query.fetchNextPage();
          }}
          onEndReachedThreshold={0.5}
          ListFooterComponent={
            query.isFetchingNextPage ? <ActivityIndicator style={{ margin: 16 }} color={c.primary} /> : undefined
          }
          ItemSeparatorComponent={() => <RowDivider inset={16} />}
          ListEmptyComponent={
            <EmptyView
              icon={ShoppingCart}
              title={search ? t('common.nothingFound') : t('moysklad.noOrders')}
              description={search ? t('moysklad.noOrdersMatch', { query: search }) : t('moysklad.noOrdersText')}
            />
          }
          renderItem={({ item }) => (
            <OrderRow
              order={item}
              onPress={() => {
                if (item.id) router.push({ pathname: '/moysklad/orders/[id]', params: { id: item.id } });
              }}
            />
          )}
        />
      </AsyncState>
    </FeatureBoundary>
  );
}
