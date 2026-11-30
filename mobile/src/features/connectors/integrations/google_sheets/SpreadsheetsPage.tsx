import { router } from 'expo-router';
import { FileSpreadsheet } from 'lucide-react-native';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ActivityIndicator, FlatList, RefreshControl, View } from 'react-native';

import { AsyncState } from '@/components/AsyncState';
import { FeatureBoundary } from '@/components/FeatureBoundary';
import { PageHeader } from '@/components/PageHeader';
import { SearchInput } from '@/components/SearchInput';
import { SkeletonList } from '@/components/Skeleton';
import { EmptyView } from '@/components/StateView';
import { errorMessage } from '@/lib/api';
import { useColors } from '@/lib/theme';
import { useDebounced } from '@/lib/useDebounced';

import { NotConnected, RowDivider, SEARCH_CONTAINER } from '../../components';
import { isNotConnectedError } from '../../errors';
import { GOOGLE_SHEETS_NAME } from './components/GoogleSheetsConnectorCard';
import { SpreadsheetRow } from './components/SpreadsheetRow';
import { useSpreadsheets } from './google_sheets.hooks';
import { normalizeSearch, SEARCH_MAX } from './google_sheets.validation';

const SEARCH_DEBOUNCE_MS = 400;

/** The user's spreadsheets: search by name, newest changes first, paged. */
export function GoogleSheetsSpreadsheetsPage() {
  const c = useColors();
  const { t } = useTranslation();
  const [search, setSearch] = useState('');
  const debouncedSearch = normalizeSearch(useDebounced(search, SEARCH_DEBOUNCE_MS));
  const isSearchPending = normalizeSearch(search) !== debouncedSearch;
  const [refreshing, setRefreshing] = useState(false);

  const query = useSpreadsheets(debouncedSearch);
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
    <View style={{ flex: 1, backgroundColor: c.bg }}>
      <PageHeader title={GOOGLE_SHEETS_NAME}>
        <SearchInput
          value={search}
          onChangeText={setSearch}
          placeholder={t('sheets.searchPlaceholder')}
          autoCapitalize="none"
          autoCorrect={false}
          maxLength={SEARCH_MAX}
          containerClassName={SEARCH_CONTAINER}
        />
      </PageHeader>
      <FeatureBoundary name="google_sheets/spreadsheets" onReset={() => void query.refetch()} fullScreen>
        <AsyncState
          query={query}
          loading={isSearchPending}
          skeleton={<SkeletonList />}
          error={(error) =>
            isNotConnectedError(error) ? <NotConnected name={GOOGLE_SHEETS_NAME} message={errorMessage(error)} /> : null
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
            ItemSeparatorComponent={() => <RowDivider inset={72} />}
            ListEmptyComponent={
              <EmptyView
                icon={FileSpreadsheet}
                title={debouncedSearch ? t('common.nothingFound') : t('sheets.empty')}
                description={
                  debouncedSearch ? t('sheets.noMatch', { query: debouncedSearch }) : t('sheets.emptyText')
                }
              />
            }
            renderItem={({ item }) => (
              <SpreadsheetRow
                spreadsheet={item}
                onPress={() =>
                  router.push({
                    pathname: '/sheets/[spreadsheetId]',
                    params: { spreadsheetId: item.id, name: item.name ?? '' },
                  })
                }
              />
            )}
          />
        </AsyncState>
      </FeatureBoundary>
    </View>
  );
}
