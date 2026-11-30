import { MessageCircle } from 'lucide-react-native';
import { useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ActivityIndicator, FlatList, KeyboardAvoidingView, Platform, View } from 'react-native';

import { AsyncState } from '@/components/AsyncState';
import { FeatureBoundary } from '@/components/FeatureBoundary';
import { FormError } from '@/components/FormError';
import { PageHeader } from '@/components/PageHeader';
import { SkeletonList } from '@/components/Skeleton';
import { EmptyView } from '@/components/StateView';
import { errorMessage, parseApiError } from '@/lib/api';
import { useColors } from '@/lib/theme';

import { ComposerBar, NotConnected } from '../../components';
import { isNotConnectedError } from '../../errors';
import { MessageBubble } from './components/MessageBubble';
import { ReplyClosedBar } from './components/ReplyClosedBar';
import { TELEGRAM_BOT_NAME } from './components/TelegramBotConnectorCard';
import { isReplyBlockedError } from './telegram_bot.errors';
import { useTelegramBotChat } from './telegram_bot.hooks';

type Blocked = 'window' | 'no_right' | null;

/** One customer chat: messages (newest at the bottom, older on scroll) and a composer. */
export function TelegramBotChatPage() {
  const c = useColors();
  const { t } = useTranslation();
  const params = useLocalSearchParams<{ chatId: string; title?: string; canReply?: string }>();
  const chatId = params.chatId ?? '';
  const [draft, setDraft] = useState('');
  const [sendError, setSendError] = useState<string | null>(null);
  const [blocked, setBlocked] = useState<Blocked>(params.canReply === '0' ? 'window' : null);
  const [refreshing, setRefreshing] = useState(false);

  const { latest, messages, loadOlder, loadingOlder, send } = useTelegramBotChat(chatId);

  const onSend = async () => {
    const text = draft.trim();
    if (!text || send.isPending) return;
    setSendError(null);
    try {
      await send.mutateAsync(text);
      setDraft('');
    } catch (e) {
      if (isReplyBlockedError(e)) {
        setBlocked(parseApiError(e).code === 'telegram_bot_no_reply_right' ? 'no_right' : 'window');
      } else {
        setSendError(errorMessage(e, t('telegramBot.notSent')));
      }
    }
  };

  const onRefresh = async () => {
    setRefreshing(true);
    try {
      await latest.refetch();
    } finally {
      setRefreshing(false);
    }
  };

  return (
    <KeyboardAvoidingView
      style={{ flex: 1, backgroundColor: c.bg }}
      behavior={Platform.OS === 'ios' ? 'padding' : undefined}
    >
      <PageHeader title={params.title || t('telegramBot.chatFallback')} inlineTitle />
      <FeatureBoundary name="telegram_bot/messages" onReset={() => void latest.refetch()} resetKey={chatId} fullScreen>
        {/* An inverted list flips its ListEmptyComponent, so the empty state stays
            in AsyncState (with its own pull-to-refresh). */}
        <AsyncState
          query={latest}
          isEmpty={messages.length === 0}
          skeleton={<SkeletonList avatar={false} />}
          empty={<EmptyView icon={MessageCircle} title={t('telegramBot.noMessages')} />}
          error={(error) =>
            isNotConnectedError(error) ? (
              <NotConnected name={TELEGRAM_BOT_NAME} message={errorMessage(error)} />
            ) : null
          }
          refreshing={refreshing}
          onRefresh={() => void onRefresh()}
        >
          <FlatList
            inverted
            data={messages}
            keyExtractor={(item) => String(item.id)}
            contentContainerStyle={{ paddingHorizontal: 10, paddingVertical: 8, flexGrow: 1 }}
            onEndReached={() => void loadOlder()}
            onEndReachedThreshold={0.3}
            ListFooterComponent={
              loadingOlder ? <ActivityIndicator style={{ margin: 12 }} color={c.primary} /> : undefined
            }
            renderItem={({ item }) => <MessageBubble message={item} />}
          />
        </AsyncState>
      </FeatureBoundary>
      {blocked ? (
        <ReplyClosedBar
          title={blocked === 'no_right' ? t('telegramBot.noReplyRightTitle') : t('telegramBot.replyClosed')}
          message={blocked === 'no_right' ? t('telegramBot.noReplyRightText') : t('telegramBot.replyClosedText')}
        />
      ) : (
        <>
          {sendError ? (
            <View style={{ paddingHorizontal: 10 }}>
              <FormError message={sendError} />
            </View>
          ) : null}
          <ComposerBar
            value={draft}
            onChangeText={(value) => {
              setDraft(value);
              if (sendError) setSendError(null);
            }}
            onSend={() => void onSend()}
            sending={send.isPending}
            placeholder={t('telegramBot.messagePlaceholder')}
          />
        </>
      )}
    </KeyboardAvoidingView>
  );
}
