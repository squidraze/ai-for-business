import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { View } from 'react-native';

import { PageHeader } from '@/components/PageHeader';
import { PagerTabsView, type PagerTab } from '@/components/PagerTabs';
import { SearchInput } from '@/components/SearchInput';
import { useColors } from '@/lib/theme';
import { useDebounced } from '@/lib/useDebounced';

import { SEARCH_CONTAINER } from '../../components';
import type { MoySkladTab } from './moysklad.api';
import { normalizeSearch, SEARCH_MAX } from './moysklad.validation';
import { MOYSKLAD_NAME } from './components/MoySkladConnectorCard';
import { OrderList } from './components/OrderList';
import { StockList } from './components/StockList';

const SEARCH_DEBOUNCE_MS = 400;
const TABS: MoySkladTab[] = ['stock', 'orders'];

/** МойСклад: stock and customer orders on swipeable tabs, with search. */
export function MoySkladPage() {
  const c = useColors();
  const { t } = useTranslation();
  const [index, setIndex] = useState(0);
  const [search, setSearch] = useState('');
  // Sent as typed minus control characters, trimmed and capped like the backend's `q`.
  const debouncedSearch = normalizeSearch(useDebounced(search, SEARCH_DEBOUNCE_MS));
  const isSearchPending = normalizeSearch(search) !== debouncedSearch;
  const tab = TABS[index] ?? 'stock';

  const tabs: PagerTab[] = [
    { id: 'stock', label: t('moysklad.stock') },
    { id: 'orders', label: t('moysklad.orders') },
  ];

  return (
    <View style={{ flex: 1, backgroundColor: c.bg }}>
      <PageHeader title={MOYSKLAD_NAME}>
        <SearchInput
          value={search}
          onChangeText={setSearch}
          placeholder={tab === 'stock' ? t('moysklad.searchStock') : t('moysklad.searchOrders')}
          autoCapitalize="none"
          autoCorrect={false}
          maxLength={SEARCH_MAX}
          containerClassName={SEARCH_CONTAINER}
        />
      </PageHeader>
      <PagerTabsView
        tabs={tabs}
        activeIndex={index}
        onIndexChange={setIndex}
        tabsContainerClassName="px-3.5 pb-2"
        renderPage={(page) =>
          page.id === 'orders' ? (
            <OrderList search={debouncedSearch} searchPending={isSearchPending} />
          ) : (
            <StockList search={debouncedSearch} searchPending={isSearchPending} />
          )
        }
      />
    </View>
  );
}
