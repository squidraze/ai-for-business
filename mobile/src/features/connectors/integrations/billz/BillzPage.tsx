import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { View } from 'react-native';

import { PageHeader } from '@/components/PageHeader';
import { PagerTabsView, type PagerTab } from '@/components/PagerTabs';
import { SearchInput } from '@/components/SearchInput';
import { useColors } from '@/lib/theme';
import { useDebounced } from '@/lib/useDebounced';

import { SEARCH_CONTAINER } from '../../components';
import { normalizeSearch, SEARCH_MAX } from './billz.validation';
import { BILLZ_NAME } from './components/BillzConnectorCard';
import { ClientList } from './components/ClientList';
import { ProductList } from './components/ProductList';
import { SalesList } from './components/SalesList';

const SEARCH_DEBOUNCE_MS = 400;
type BillzTab = 'products' | 'sales' | 'clients';
const TABS: BillzTab[] = ['products', 'sales', 'clients'];

/** BILLZ: products with stock, sales and customers on swipeable tabs, with one search field. */
export function BillzPage() {
  const c = useColors();
  const { t } = useTranslation();
  const [index, setIndex] = useState(0);
  const [search, setSearch] = useState('');
  // What is sent: no control characters, trimmed, at most SEARCH_MAX (the backend's `q` rule).
  const debouncedSearch = normalizeSearch(useDebounced(search, SEARCH_DEBOUNCE_MS));
  const isSearchPending = normalizeSearch(search) !== debouncedSearch;
  const tab = TABS[index] ?? 'products';

  const tabs: PagerTab[] = TABS.map((id) => ({ id, label: t(`billz.tabs.${id}`) }));

  return (
    <View style={{ flex: 1, backgroundColor: c.bg }}>
      <PageHeader title={BILLZ_NAME}>
        <SearchInput
          value={search}
          onChangeText={setSearch}
          placeholder={t(`billz.search.${tab}`)}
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
        renderPage={(page) => {
          const id = page.id as BillzTab;
          // Sales are filtered on the device as you type: no request to wait for.
          if (id === 'sales') return <SalesList search={search} searchPending={false} />;
          if (id === 'clients') return <ClientList search={debouncedSearch} searchPending={isSearchPending} />;
          return <ProductList search={debouncedSearch} searchPending={isSearchPending} />;
        }}
      />
    </View>
  );
}
