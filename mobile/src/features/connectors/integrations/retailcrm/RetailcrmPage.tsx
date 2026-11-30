import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { View } from 'react-native';

import { PageHeader } from '@/components/PageHeader';
import { PagerTabsView, type PagerTab } from '@/components/PagerTabs';
import { SearchInput } from '@/components/SearchInput';
import { useColors } from '@/lib/theme';
import { useDebounced } from '@/lib/useDebounced';

import { SEARCH_CONTAINER } from '../../components';
import type { RetailcrmTab } from './retailcrm.api';
import { RetailcrmList } from './components/RetailcrmList';
import { cleanSearch, SEARCH_MAX } from './retailcrm.validation';

const SEARCH_DEBOUNCE_MS = 400;
const TABS: RetailcrmTab[] = ['orders', 'customers'];

/** RetailCRM: orders and customers on swipeable tabs, with search. */
export function RetailcrmPage() {
  const c = useColors();
  const { t } = useTranslation();
  const [index, setIndex] = useState(0);
  const [search, setSearch] = useState('');
  const debouncedSearch = cleanSearch(useDebounced(search, SEARCH_DEBOUNCE_MS));
  const isSearchPending = cleanSearch(search) !== debouncedSearch;
  const tab = TABS[index] ?? 'orders';

  const tabs: PagerTab[] = [
    { id: 'orders', label: t('retailcrm.orders') },
    { id: 'customers', label: t('retailcrm.customers') },
  ];

  return (
    <View style={{ flex: 1, backgroundColor: c.bg }}>
      <PageHeader title={t('retailcrm.title')}>
        <SearchInput
          value={search}
          onChangeText={setSearch}
          placeholder={tab === 'orders' ? t('retailcrm.searchOrders') : t('retailcrm.searchCustomers')}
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
        renderPage={(page) => (
          <RetailcrmList tab={page.id as RetailcrmTab} search={debouncedSearch} searchPending={isSearchPending} />
        )}
      />
    </View>
  );
}
