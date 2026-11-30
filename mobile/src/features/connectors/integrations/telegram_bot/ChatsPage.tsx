import { MessageCircleMore } from 'lucide-react-native';
import { router } from 'expo-router';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { FlatList, RefreshControl, View } from 'react-native';

import { AsyncState } from '@/components/AsyncState';
import { FeatureBoundary } from '@/components/FeatureBoundary';
import { PageHeader } from '@/components/PageHeader';
import { SearchInput } from '@/components/SearchInput';
import { EmptyView } from '@/components/StateView';
import { errorMessage } from '@/lib/api';
import { useColors } from '@/lib/theme';
import { useDebounced } from '@/lib/useDebounced';

import { NotConnected, RowDivider, SEARCH_CONTAINER } from '../../components';
import { isNotConnectedError } from '../../errors';
import { ChatRow } from './components/ChatRow';
import { TELEGRAM_BOT_NAME } from './components/TelegramBotConnectorCard';
import { useTelegramBotChats } from './telegram_bot.hooks';

const SEARCH_DEBOUNCE_MS = 400;

/** Private customer chats the Business bot has seen, with search. */
export function TelegramBotChatsPage() {
  const c = useColors();
  const { t } = useTranslation();
  const [search, setSearch] = useState('');
  const debouncedSearch = useDebounced(search, SEARCH_DEBOUNCE_MS).trim();
  const isSearchPending = search.trim() !== debouncedSearch;
  const [refreshing, setRefreshing] = useState(false);

  const query = useTelegramBotChats(debouncedSearch);
  const items = query.data ?? [];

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
      <PageHeader title={TELEGRAM_BOT_NAME}>
        <SearchInput
          value={search}
          onChangeText={setSearch}
          placeholder={t('telegramBot.searchPlaceholder')}
          autoCapitalize="none"
          containerClassName={SEARCH_CONTAINER}
        />
      </PageHeader>
      <FeatureBoundary name="telegram_bot/chats" onReset={() => void query.refetch()} fullScreen>
        <AsyncState
          query={query}
          loading={isSearchPending}
          error={(error) =>
            isNotConnectedError(error) ? (
              <NotConnected name={TELEGRAM_BOT_NAME} message={errorMessage(error)} />
            ) : null
          }
          refreshing={refreshing}
          onRefresh={() => void onRefresh()}
        >
          <FlatList
            data={items}
            keyExtractor={(item, index) => String(item?.id ?? index)}
            contentContainerStyle={{ flexGrow: 1 }}
            keyboardShouldPersistTaps="handled"
            refreshControl={
              <RefreshControl
                refreshing={refreshing}
                onRefresh={() => void onRefresh()}
                tintColor={c.primary}
                colors={[c.primary]}
              />
            }
            ItemSeparatorComponent={() => <RowDivider inset={76} />}
            ListEmptyComponent={
              <EmptyView
                icon={MessageCircleMore}
                title={debouncedSearch ? t('common.nothingFound') : t('telegramBot.noChats')}
                description={
                  debouncedSearch
                    ? t('telegramBot.noMatch', { query: debouncedSearch })
                    : t('telegramBot.noChatsText')
                }
              />
            }
            renderItem={({ item }) => (
              <ChatRow
                chat={item}
                onPress={() =>
                  router.push({
                    pathname: '/telegram-bot/[chatId]',
                    params: {
                      chatId: String(item.id),
                      title: typeof item.title === 'string' ? item.title : '',
                      canReply: item.can_reply === false ? '0' : '1',
                    },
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
