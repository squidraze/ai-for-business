import { Package } from 'lucide-react-native';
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
import { useBillzProducts } from '../../billz.hooks';
import { BILLZ_NAME } from '../BillzConnectorCard';
import { ProductRow } from '../ProductRow';

/** Products tab: catalog with stock per shop, searched by name / SKU / barcode. */
export function ProductList({ search, searchPending }: { search: string; searchPending: boolean }) {
  const c = useColors();
  const { t } = useTranslation();
  const [refreshing, setRefreshing] = useState(false);
  const query = useBillzProducts(search);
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
    <FeatureBoundary name="billz/products" onReset={() => void query.refetch()} fullScreen>
      <AsyncState
        query={query}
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
              icon={Package}
              title={search ? t('common.nothingFound') : t('billz.noProducts')}
              description={search ? t('billz.noProductsMatch', { query: search }) : undefined}
            />
          }
          renderItem={({ item }) => <ProductRow product={item} />}
        />
      </AsyncState>
    </FeatureBoundary>
  );
}
