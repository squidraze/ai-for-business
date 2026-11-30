import { MessageSquareText } from 'lucide-react-native';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ActivityIndicator, FlatList, RefreshControl, View } from 'react-native';

import { AsyncState } from '@/components/AsyncState';
import { FeatureBoundary } from '@/components/FeatureBoundary';
import { PageHeader } from '@/components/PageHeader';
import { SegmentedSwitch, type SegmentedItem } from '@/components/SegmentedSwitch';
import { EmptyView } from '@/components/StateView';
import { errorMessage } from '@/lib/api';
import { useColors } from '@/lib/theme';

import { NotConnected, RowDivider, SEARCH_CONTAINER } from '../../components';
import { isNotConnectedError } from '../../errors';
import { BalanceCard } from './components/BalanceCard';
import { ESKIZ_NAME } from './components/EskizConnectorCard';
import { SmsRow, SmsRowSkeleton } from './components/SmsRow';
import type { EskizPeriod } from './eskiz.api';
import { useEskizBalance, useEskizMessages } from './eskiz.hooks';
import { isEskizPeriod } from './eskiz.validation';

/**
 * Eskiz SMS: the balance and the SMS sent over a chosen period. Sending happens
 * through the AI chat, with an approval card — there is no compose screen here.
 */
export function EskizSmsPage() {
  const c = useColors();
  const { t } = useTranslation();
  const [period, setPeriod] = useState<EskizPeriod>('30');
  const [refreshing, setRefreshing] = useState(false);
  const balance = useEskizBalance();
  const messages = useEskizMessages(Number(period));
  const items = messages.data?.pages.flatMap((page) => page.items ?? []) ?? [];

  const periods: SegmentedItem<EskizPeriod>[] = [
    { value: '7', label: t('eskiz.period7') },
    { value: '30', label: t('eskiz.period30') },
    { value: '90', label: t('eskiz.period90') },
  ];

  const onRefresh = async () => {
    setRefreshing(true);
    try {
      await Promise.all([balance.refetch(), messages.refetch()]);
    } finally {
      setRefreshing(false);
    }
  };

  // A stale balance stays on screen when a refetch fails; the error shows only without a value.
  const balanceError = balance.isError && balance.data === undefined ? errorMessage(balance.error) : null;

  const header = (
    <FeatureBoundary name="eskiz/balance" onReset={() => void balance.refetch()}>
      <BalanceCard
        balance={balance.data?.balance}
        currency={balance.data?.currency}
        loading={balance.isLoading}
        error={balanceError}
        onRetry={() => void balance.refetch()}
      />
    </FeatureBoundary>
  );

  return (
    <View style={{ flex: 1, backgroundColor: c.bg }}>
      <PageHeader title={ESKIZ_NAME} subtitle={t('eskiz.subtitle')}>
        <SegmentedSwitch
          items={periods}
          value={period}
          onChange={(value) => {
            if (isEskizPeriod(value)) setPeriod(value);
          }}
          containerClassName={SEARCH_CONTAINER}
        />
      </PageHeader>
      <FeatureBoundary name="eskiz/messages" onReset={() => void messages.refetch()} resetKey={period} fullScreen>
        <AsyncState
          query={messages}
          skeleton={
            <View>
              {header}
              <SmsRowSkeleton />
            </View>
          }
          error={(error) =>
            isNotConnectedError(error) ? <NotConnected name={ESKIZ_NAME} message={errorMessage(error)} /> : null
          }
          refreshing={refreshing}
          onRefresh={() => void onRefresh()}
        >
          <FlatList
            data={items}
            keyExtractor={(item, index) => item.id || item.request_id || String(index)}
            contentContainerStyle={{ flexGrow: 1, paddingBottom: 24 }}
            refreshControl={
              <RefreshControl
                refreshing={refreshing}
                onRefresh={() => void onRefresh()}
                tintColor={c.primary}
                colors={[c.primary]}
              />
            }
            ListHeaderComponent={header}
            onEndReached={() => {
              if (messages.hasNextPage && !messages.isFetchingNextPage) void messages.fetchNextPage();
            }}
            onEndReachedThreshold={0.5}
            ListFooterComponent={
              messages.isFetchingNextPage ? <ActivityIndicator style={{ margin: 16 }} color={c.primary} /> : undefined
            }
            ItemSeparatorComponent={() => <RowDivider inset={16} />}
            ListEmptyComponent={
              <EmptyView
                icon={MessageSquareText}
                title={t('eskiz.empty')}
                description={t('eskiz.emptyText', { days: Number(period) })}
              />
            }
            renderItem={({ item }) => <SmsRow sms={item} />}
          />
        </AsyncState>
      </FeatureBoundary>
    </View>
  );
}
