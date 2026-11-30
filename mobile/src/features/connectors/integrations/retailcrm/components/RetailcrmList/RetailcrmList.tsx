import { router } from 'expo-router';
import { ShoppingCart, Users } from 'lucide-react-native';
import { useState, type ReactElement } from 'react';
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
import type { RetailcrmCustomer, RetailcrmOrder, RetailcrmTab } from '../../retailcrm.api';
import { useRetailcrmCustomers, useRetailcrmOrders } from '../../retailcrm.hooks';
import { CustomerRow } from '../CustomerRow';
import { OrderRow } from '../OrderRow';
import { RETAILCRM_NAME } from '../RetailcrmConnectorCard';

type Props = {
  /** Debounced, trimmed query. */
  search: string;
  /** The typed query hasn't been debounced yet: show the skeleton right away. */
  searchPending: boolean;
};

/** One page of the RetailCRM pager: orders or customers matching `search`. */
export function RetailcrmList({ tab, ...props }: Props & { tab: RetailcrmTab }) {
  return tab === 'orders' ? <OrdersList {...props} /> : <CustomersList {...props} />;
}

function OrdersList({ search, searchPending }: Props) {
  const { t } = useTranslation();
  const query = useRetailcrmOrders(search);
  const items = query.data?.pages.flatMap((page) => page.items ?? []) ?? [];
  return (
    <PagedList<RetailcrmOrder>
      name="retailcrm/orders"
      query={query}
      items={items}
      searchPending={searchPending}
      avatar={false}
      empty={
        <EmptyView
          icon={ShoppingCart}
          title={search ? t('common.nothingFound') : t('retailcrm.noOrders')}
          description={search ? t('retailcrm.noOrdersMatch', { query: search }) : undefined}
        />
      }
      renderItem={(order) => (
        <OrderRow
          order={order}
          onPress={() => router.push({ pathname: '/retailcrm/orders/[id]', params: { id: order.id } })}
        />
      )}
    />
  );
}

function CustomersList({ search, searchPending }: Props) {
  const { t } = useTranslation();
  const query = useRetailcrmCustomers(search);
  const items = query.data?.pages.flatMap((page) => page.items ?? []) ?? [];
  return (
    <PagedList<RetailcrmCustomer>
      name="retailcrm/customers"
      query={query}
      items={items}
      searchPending={searchPending}
      avatar
      empty={
        <EmptyView
          icon={Users}
          title={search ? t('common.nothingFound') : t('retailcrm.noCustomers')}
          description={search ? t('retailcrm.noCustomersMatch', { query: search }) : undefined}
        />
      }
      renderItem={(customer) => (
        <CustomerRow
          customer={customer}
          onPress={() => router.push({ pathname: '/retailcrm/customers/[id]', params: { id: customer.id } })}
        />
      )}
    />
  );
}

type InfiniteQuery = {
  isLoading: boolean;
  isError: boolean;
  isFetching: boolean;
  error: unknown;
  data?: unknown;
  refetch: () => Promise<unknown>;
  hasNextPage: boolean;
  isFetchingNextPage: boolean;
  fetchNextPage: () => Promise<unknown>;
};

function PagedList<T extends { id: string }>({
  name,
  query,
  items,
  searchPending,
  avatar,
  empty,
  renderItem,
}: {
  name: string;
  query: InfiniteQuery;
  items: T[];
  searchPending: boolean;
  avatar: boolean;
  empty: ReactElement;
  renderItem: (item: T) => ReactElement;
}) {
  const c = useColors();
  const [refreshing, setRefreshing] = useState(false);

  const onRefresh = async () => {
    setRefreshing(true);
    try {
      await query.refetch();
    } finally {
      setRefreshing(false);
    }
  };

  return (
    <FeatureBoundary name={name} onReset={() => void query.refetch()} fullScreen>
      <AsyncState
        query={query}
        loading={searchPending}
        skeleton={<SkeletonList avatar={avatar} />}
        error={(error) =>
          isNotConnectedError(error) ? <NotConnected name={RETAILCRM_NAME} message={errorMessage(error)} /> : null
        }
        refreshing={refreshing}
        onRefresh={() => void onRefresh()}
      >
        <FlatList
          data={items}
          keyExtractor={(item) => String(item.id)}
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
          ItemSeparatorComponent={() => <RowDivider inset={avatar ? 68 : 16} />}
          ListEmptyComponent={empty}
          renderItem={({ item }) => renderItem(item)}
        />
      </AsyncState>
    </FeatureBoundary>
  );
}
